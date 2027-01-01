"""Offline health checks use disposable directories and no model or user files."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skilldesk.catalog import Catalog
from skilldesk.demo import create_demo
from skilldesk.resources import inspect_resources


class HealthTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        for folder in (".codex",".claude",".gemini"):
            (self.home / folder).mkdir()
        self.db = Catalog(self.home, self.root / "data", read_only=True)
        self.db.settings["activity"] = False

    def write(self, path, text):
        path = self.home / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def skill(self, name, body="正文", header="", folder=".agents"):
        return self.write(folder+"/skills/"+name+"/SKILL.md",
                          f"---\nname: {name}\ndescription: 用途\n{header}---\n{body}\n")

    def result(self, name, agent=None):
        snap = self.db.snapshot()
        item = next(x for x in snap["items"] if x["name"] == name and x["scope"] == "user")
        issues = snap["health"].get(item["id"], [])
        return [i for i in issues if not agent or i.get("agent",agent) == agent]

    def codes(self, name, agent=None):
        return {i["code"] for i in self.result(name,agent)}

    def test_moved_vs_missing_and_non_destructive_recheck(self):
        p = self.skill("brief", "原文不应该外泄\npython3 ~/.codex/skills/brief/scripts/run.py\n"
                       "python3 scripts/missing.py\n[说明](references/使用说明.md)")
        source = p.read_bytes()
        marker = self.home / "executed"
        self.write(p.parent / "scripts/run.py", f"open('{marker}', 'w').close()")
        issues = self.result("brief")
        self.assertEqual(self.codes("brief"), {"moved","script","resource"})
        actual = next(i for i in issues if i["code"]=="moved")
        self.assertEqual(actual["line"],6)
        self.assertEqual(actual["found"],str(p.parent / "scripts/run.py"))
        self.assertNotIn("原文不应该外泄", json.dumps(self.db.snapshot(),ensure_ascii=False))
        self.assertFalse(marker.exists())
        self.assertFalse(self.db.data.exists())
        self.assertEqual(source,p.read_bytes())
        self.write(p.parent / "scripts/missing.py", "# file")
        self.write(p.parent / "references/使用说明.md", "# 说明")
        p.write_text(p.read_text().replace("~/.codex/skills/brief/",""))
        self.db.request("refresh", {})
        self.assertFalse(self.result("brief"))

    def test_examples_variables_urls_and_unsafe_paths_not_probed(self):
        self.skill("demo", "示例 `scripts/placeholder.py`\n"
                   "https://example.org/scripts/abc.py\n../scripts/out.py\nscripts/../foo.py\n"
                   "scripts/.env\nscripts/a*.py\nscripts/${name}.py\nreferences/secrets/my.key\n"
                   "`scripts/name.py` and `scripts/name.py`\n"
                   "- **Examples:** `assets/logo.png`\n")
        self.assertEqual([v["evidence"] for v in self.result("demo")],["scripts/name.py"])

    def test_executable_requires_direct_call(self):
        p = self.skill("runner","python scripts/a.py\n./scripts/b.sh")
        for name in ("a.py","b.sh"):
            self.write(p.parent / "scripts" / name,"# do not run").chmod(0o600)
        self.assertEqual([v["evidence"] for v in self.result("runner")],["scripts/b.sh"])
        self.assertEqual(self.codes("runner"),{"execute"})
        (p.parent / "scripts/b.sh").chmod(0o700)
        self.db.request("refresh",{})
        self.assertFalse(self.result("runner"))

    def test_resource_link_is_not_followed_and_scan_is_bounded(self):
        p=self.skill("runner","`scripts/real.py`")
        (p.parent / "scripts").symlink_to(self.root)
        self.assertEqual(self.codes("runner"),{"link"})
        counts,issues=inspect_resources(p,"scripts/a.py\nscripts/b.py",self.home,[1])
        self.assertTrue(counts["partial"])
        self.assertEqual(len(issues),1)

    def test_long_lines_and_repeated_calls_have_bounded_work(self):
        p = self.skill("probe")
        self.write(p.parent / "scripts/driver.sh", "# stub").chmod(0o700)
        raw = ("scripts/a.py " * 1024) + "\n" + "./scripts/driver.sh\n" * 1000 + "scripts/file.py"
        budget = [5]
        counts, issues = inspect_resources(p, raw, self.home, budget)
        self.assertEqual(counts, {"partial": True, "references": 2})
        self.assertEqual(budget, [3])
        self.assertEqual([v["line"] for v in issues], [1002])

    def test_ordinary_file_link_ignored_and_broken_project_link_has_a_client(self):
        ordinary = self.write("help.md", "help")
        skills = self.home / "Projects/foo/.codex/skills"
        skills.mkdir(parents=True)
        (skills / "help.md").symlink_to(ordinary)
        (skills / "bad").symlink_to(self.home / "gone")
        self.db.settings["projects"] = [str(self.home / "Projects")]
        missed = self.db.snapshot()["missedSkills"]
        self.assertEqual([(x["name"], x["scope"], x["agents"]) for x in missed],
                         [("bad", "project", ["codex"])])

    def test_missing_symlink_is_not_lost_or_registered(self):
        p=self.home/".codex/skills/broken"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.symlink_to(self.home / "gone")
        s=self.db.snapshot()
        self.assertFalse(s["items"])
        self.assertEqual(s["missedSkills"][0]["path"],str(p))
        self.assertEqual(s["missedSkills"][0]["agents"],["codex"])
        self.assertNotIn("gone",json.dumps(s["missedSkills"]))

    def test_configuration_permission_and_manual_only_are_distinct(self):
        self.skill("personal",folder=".claude")
        self.skill("manual",header="disable-model-invocation: true\n",folder=".claude")
        self.write(".claude/settings.json",'{"permissions":{"deny":["Skill(personal)"]}}')
        self.assertEqual(self.codes("personal"),{"policy"})
        self.assertFalse(self.result("manual"))

    def test_tool_declared_not_executed_and_env_is_private(self):
        self.skill("worker",header='metadata:\n  requires:\n    bins: ["demo-tool", "ss-never-here"]\n'
                                    '    env: ["PRIVATE_TOKEN"]\n    runtime: Python 3.11\nmodel: example\n')
        marker=self.home / "marker"
        binary=self.write(".local/bin/demo-tool",f"#!/bin/sh\ntouch '{marker}'")
        binary.chmod(0o600)
        with patch.dict("os.environ", {"PRIVATE_TOKEN":"secret-value"}):
            self.assertEqual(self.codes("worker"),{"tool","tool-access","env"})
            raw=json.dumps(self.db.snapshot())
            self.assertNotIn("secret-value",raw)
            self.assertNotIn("PRIVATE_TOKEN",raw)
        binary.chmod(0o700)
        self.db.request("refresh",{})
        self.assertEqual(self.codes("worker"),{"tool","env"})
        self.assertFalse(marker.exists())

    def test_off_in_one_agent_and_project_cannot_supply_personal_dependency(self):
        header=lambda key: f'metadata:\n  requires:\n    skills: ["{key}"]\n'
        self.skill("writer",header=header("fetch"))
        self.skill("fetch",header=header("shared"))
        self.skill("shared")
        self.skill("editor",header=header("writer"),folder=".claude")
        self.skill("writer",folder="Projects/a/.claude")
        self.db.settings["projects"]=[str(self.home / "Projects")]
        self.write(".gemini/settings.json",'{"skills":{"disabled":["shared"]}}')
        self.assertEqual(self.codes("editor","claude"),{"dependency-missing"})
        self.assertEqual(self.codes("writer","gemini"),{"dependency-chain"})
        self.assertEqual(self.codes("fetch","gemini"),{"dependency-off"})
        self.assertFalse(self.result("writer","codex"))
        self.assertFalse(self.result("fetch","codex"))

    def test_disabled_skill_not_automatically_unhealthy(self):
        self.skill("optout")
        self.write(".gemini/settings.json",'{"skills":{"disabled":["optout"]}}')
        self.assertFalse(self.result("optout"))

    def test_global_restrictions_are_reported_once_per_platform(self):
        self.skill("g1")
        self.skill("g2")
        self.skill("c1", folder=".claude")
        self.skill("c2", folder=".claude")
        self.write(".gemini/settings.json", '{"admin":{"skills":{"enabled":false}}}')
        self.write(".claude/settings.json", '{"permissions":{"deny":["Skill(*)"]}}')
        s = self.db.snapshot()
        self.assertFalse(s["health"])
        limited = [agent for states in s["states"].values() for agent, value in states.items()
                   if value.get("configurationUnavailable") and not value["writable"]]
        self.assertCountEqual(limited, ["gemini", "gemini", "claude", "claude"])

    def test_dependency_cycle_only_marks_members_and_respects_the_client(self):
        for name, other in [("a", "b"), ("b", "a"), ("c", "a")]:
            self.skill(name, header=f'requires:\n  skills: ["{other}"]\n')
        self.write(".gemini/settings.json", '{"skills":{"disabled":["b"]}}')
        self.assertEqual(self.codes("a", "codex"), {"cycle"})
        self.assertEqual(self.codes("b", "codex"), {"cycle"})
        self.assertFalse(self.result("c", "codex"))
        self.assertEqual(self.codes("a", "gemini"), {"dependency-off"})
        self.assertEqual(self.codes("c", "gemini"), {"dependency-chain"})

    def test_dependency_chain_points_to_root_problem(self):
        for child, parent in [("report", "format"), ("format", "render")]:
            self.skill(child, header=f'requires:\n  skills: ["{parent}"]\n')
        self.skill("render", "python3 scripts/render.py")
        root = next(x for x in self.db.snapshot()["items"] if x["name"] == "render")
        for child in ("report", "format"):
            issue, = self.result(child, "gemini")
            self.assertEqual(issue["related"], root["id"])
            self.assertEqual(issue["code"], "dependency-chain")

    def test_missing_client_is_not_a_fault_on_each_shared_file(self):
        (self.home / ".gemini").rmdir()
        self.skill("first")
        self.skill("second")
        snapshot = self.db.snapshot()
        self.assertFalse(snapshot["health"])
        self.assertTrue(all(item["gemini"].get("configurationUnavailable")
                            for item in snapshot["states"].values()))

    def test_header_invalid_and_conflicting_entry(self):
        self.write(".agents/skills/broken/SKILL.md","---\nname: broken\n---\ntext\n")
        p=self.skill("empty",body="")
        self.write(p.parent / "SKILL.md.disabled",p.read_text())
        self.assertIn("header",self.codes("broken"))
        self.assertEqual(self.codes("empty"),{"conflict","empty"})

    def test_switch_and_undo_rebuild_health_without_touching_another_client(self):
        self.db=create_demo(self.root)
        s=self.db.snapshot()
        ident=next(x['id'] for x in s["items"] if x["name"]=="lark-shared")
        self.assertFalse(self.result("lark-doc","codex"))
        self.assertEqual(self.codes("lark-doc","claude"),{"dependency-missing"})
        prev=self.db.request("preview",dict(revision=s["revision"],changes=[
            dict(id=ident,agent="codex",state="off")]))
        self.assertFalse(self.result("lark-doc","codex"))
        changed=self.db.request("apply",dict(revision=s["revision"],token=prev["token"],confirm=True))
        self.assertEqual(self.codes("lark-doc","codex"),{"dependency-off"})
        self.assertFalse(self.result("lark-doc","gemini"))
        self.db.request("undo",dict(revision=changed["revision"],id=changed["history"][0]["id"],confirm=True))
        self.assertFalse(self.result("lark-doc","codex"))
