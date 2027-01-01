import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from skilldesk.scan import MAX_FILE, compare_resources, scan


def manifest(name="example", extra="", body="private instructions"):
    return f"---\nname: {name}\ndescription: 示例用途\n{extra}---\n{body}\n"


class InventoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / "home"
        self.home.mkdir()

    def write(self, path, text):
        target = self.home / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return target

    def link(self, path, target):
        dest = self.home / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.symlink_to(target)
        return dest

    def test_redirected_home_does_not_open_live_resources(self):
        self.write(".agents/skills/demo/SKILL.md", manifest("demo"))
        folders = []
        original = os.scandir

        def watch(path):
            folders.append(Path(path))
            return original(path)

        with patch.dict(os.environ, {"HOME": str(self.home)}), patch("os.scandir", watch):
            inventory = scan(Path.home())
        self.assertEqual([i["name"] for i in inventory["items"]], ["demo"])
        self.assertTrue(folders)
        self.assertTrue(all(self.home in folder.parents for folder in folders))

    def test_skills_folder_cannot_expand_to_entire_home(self):
        self.write("private-notes/something/SKILL.md", manifest("other"))
        self.link(".agents/skills", self.home)
        inventory = scan(self.home)
        self.assertFalse(inventory["items"])
        self.assertTrue(inventory["warnings"])

    def test_shared_directories_collapse_but_independent_copies_do_not(self):
        original = self.write("projects/cards/SKILL.md", manifest("cards"))
        for root in (".agents", ".cursor", ".grok", ".claude"):
            self.link(root + "/skills/cards", original.parent)
        self.write(".codex/skills/cards/SKILL.md", manifest("cards"))
        data = scan(self.home)
        self.assertEqual(data["warnings"], [])
        self.assertEqual(len(data["items"]), 2)
        shared, copy = data["items"]
        self.assertEqual(shared["path"], str(original))
        self.assertEqual(shared["size"], original.stat().st_size)
        self.assertEqual(shared["hash"], hashlib.sha256(original.read_bytes()).hexdigest())
        self.assertEqual(shared["hash"], copy["hash"])
        self.assertNotEqual(shared["id"], copy["id"])
        self.assertEqual(len(shared["entries"]), 4)
        self.assertTrue(all(e["link"] for e in shared["entries"]))
        self.assertEqual({agent for e in shared["entries"] for agent in e["agents"]},
                         {"codex", "gemini", "cursor", "grok", "claude"})
        original.write_text(manifest("cards", body="updated"))
        updated = scan(self.home, [self.home / "projects"])["items"][0]
        self.assertEqual(shared["id"], updated["id"])
        self.assertEqual(updated["scope"], "user")
        self.assertEqual(len(updated["entries"]), 5)
        self.assertNotEqual(shared["hash"], updated["hash"])

    def test_duplicate_hard_links(self):
        item = self.write(".agents/skills/alpha/SKILL.md", manifest("alpha"))
        target = self.home / ".claude/skills/alpha/SKILL.md"
        target.parent.mkdir(parents=True)
        os.link(item, target)
        records = scan(self.home)["items"]
        self.assertEqual(len(records), 1)
        self.assertEqual(len(records[0]["entries"]), 2)

    def test_one_document_used_as_both_rule_and_skill(self):
        original = self.write(".agents/skills/dual/SKILL.md", manifest("dual"))
        self.link(".claude/CLAUDE.md", original)
        records = scan(self.home)["items"]
        self.assertEqual({r["kind"] for r in records}, {"skill", "rule"})
        self.assertEqual(len({r["id"] for r in records}), 2)

    def test_metadata_visibility_and_no_instruction_body(self):
        extra = ("disable-model-invocation: true\nuser-invocable: false\n"
                 "metadata:\n  version: '2.7.1'\n  author: Demo Author\n")
        self.write(".agents/skills/job-scout/SKILL.md",
                   manifest("job-scout", extra, "secret-detail\ncd ~/.Codex/skills/job-scout/scripts"))
        self.write(".agents/skills/job-scout/agents/openai.yaml",
                   "interface:\n  display_name: 岗位搜索\npolicy:\n  allow_implicit_invocation: false\n")
        self.write(".agents/.skill-lock.json", json.dumps({"skills": {"job-scout": {
            "source": "github.com", "installedAt": "2026-01-01T02:03:04Z",
            "sourceUrl": "https://" + "private:token" + "@" + "example.invalid/private",
        }}}))
        item = scan(self.home)["items"][0]
        self.assertEqual(item["displayName"], "岗位搜索")
        self.assertEqual(item["version"], "2.7.1")
        self.assertEqual(item["author"], "Demo Author")
        self.assertEqual(item["installedAt"], "2026-01-01T02:03:04Z")
        self.assertEqual(item["source"], "github.com")
        self.assertFalse(item["userInvocable"])
        self.assertFalse(item["allowImplicitInvocation"])
        self.assertTrue(item["disableModelInvocation"])
        self.assertIn("~/.Codex/skills/job-scout/scripts", item["risks"][0])
        text = json.dumps(item)
        self.assertNotIn("secret-detail", text)
        self.assertNotIn("private:token", text)
        self.assertNotIn("body", item)
        self.assertNotIn("developedAt", item)

    def test_development_uses_only_explicit_fields(self):
        self.write(".agents/skills/one/SKILL.md", manifest(
            "one", "development_platform: Gemini CLI\ncreated_at: 2024-02-29\n"
                   "metadata:\n  created_by_agent: Codex\n  created: '2025-01-01'\n"))
        self.write(".codex/skills/two/SKILL.md", manifest(
            "two", "metadata:\n  created_by_agent: Claude Code\n  created: '2026-01-09'\n"))
        self.write(".claude/skills/three/SKILL.md", manifest(
            "three", "author: Codex\ncreated: '2026-02-29'\n"))
        self.write(".codex/AGENTS.md", "created_by_agent: Gemini CLI")
        for parser in ("default", "basic"):
            with self.subTest(parser=parser):
                if parser == "basic":
                    with patch("skilldesk.scan.yaml", None):
                        rows = scan(self.home)["items"]
                else:
                    rows = scan(self.home)["items"]
                result = {r["name"]: (r["developmentPlatform"], r["developmentDay"]) for r in rows}
                self.assertEqual(result, {"one": ("Gemini CLI", "2024-02-29"),
                                          "two": ("Claude Code", "2026-01-09"),
                                          "three": ("", ""), "AGENTS.md": ("", "")})

    def test_yaml_blocks_crlf_bom_and_basic_fallback(self):
        self.write(".claude/skills/notes/SKILL.md",
                   "\ufeff---\r\nname: notes\r\ndescription: >-\r\n  总结会议\r\n  生成纪要\r\n---\r\n正文")
        for fallback in (False, True):
            with self.subTest(fallback=fallback):
                if fallback:
                    with patch("skilldesk.scan.yaml", None):
                        item = scan(self.home)["items"][0]
                else:
                    item = scan(self.home)["items"][0]
                self.assertTrue(item["valid"])
                self.assertEqual(item["description"], "总结会议 生成纪要")
                self.assertNotIn("正文", json.dumps(item, ensure_ascii=False))

    def test_plain_multiline_description_and_invalid_yaml_fallback(self):
        self.write(".claude/skills/note/SKILL.md",
                   "---\nname: note\ndescription:\n  整理纪要\n  提取任务\n---\n正文")
        self.write(".claude/skills/invalid/SKILL.md",
                   "---\nname: invalid\ndescription: broken: mapping\n---\n文本")
        with patch("skilldesk.scan.yaml", None):
            items = {r["name"]: r for r in scan(self.home)["items"]}
        self.assertEqual(items["note"]["description"], "整理纪要 提取任务")
        self.assertFalse(items["invalid"]["valid"])

    def test_resource_change_and_no_script_execution(self):
        self.write(".codex/skills/one/SKILL.md", manifest("one"))
        script = self.write(".codex/skills/one/scripts/build.py",
                            f"open({str(self.home / 'executed')!r}, 'w').close()")
        first = scan(self.home)["items"][0]
        script.write_text("print(1)")
        second = scan(self.home)["items"][0]
        self.assertEqual(first["hash"], second["hash"])
        self.assertNotEqual(first["packageHash"], second["packageHash"])
        self.assertTrue(first["packageModified"])
        self.assertFalse((self.home / "executed").exists())

    def test_compare_resources_lists_relative_paths_only(self):
        for place in (".agents", ".codex"):
            self.write(f"{place}/skills/one/SKILL.md", manifest("one", body=place))
            self.write(f"{place}/skills/one/scripts/main.py", f"private {place}")
            self.write(f"{place}/skills/one/assets/icon.svg", "same")
            self.write(f"{place}/skills/one/scripts/.env", place)
            self.write(f"{place}/skills/one/data.txt", place)
        self.write(".agents/skills/one/scripts/old.sh", "never execute")
        self.write(".codex/skills/one/references/new/文档.md", "never expose")
        a, b = scan(self.home)["items"]
        self.assertEqual(compare_resources(a, b), {"available": True, "changes": [
            {"path": "references/new/文档.md", "kind": "added"},
            {"path": "scripts/main.py", "kind": "changed"},
            {"path": "scripts/old.sh", "kind": "removed"},
        ]})
        self.assertEqual(compare_resources(a, a), {"available": True, "changes": []})
        self.assertEqual(compare_resources(b, a)["changes"][0]["kind"], "removed")

    def test_resource_compare_rejects_stale_unsafe_and_incomplete_inputs(self):
        self.write(".agents/skills/one/SKILL.md", manifest("one"))
        doc = self.write(".codex/skills/one/SKILL.md", manifest("one"))
        script = self.write(".codex/skills/one/scripts/main.py", "first")
        a, b = scan(self.home)["items"]
        unavailable = {"available": False, "changes": []}
        for bad in (None, {}, dict(a, packageHash=""), dict(a, packageHash="abc"),
                    dict(a, hash="wrong"), dict(a, path="SKILL.md"), dict(a, kind="rule")):
            self.assertEqual(compare_resources(bad, b), unavailable)
        script.write_text("second")
        self.assertEqual(compare_resources(a, b), unavailable)
        script.write_text("first")
        doc.write_text(manifest("one", body="local edits"))
        self.assertEqual(compare_resources(a, b), unavailable)
        doc.write_text(manifest("one"))
        self.link(".codex/skills/one/scripts/alias", script)
        self.assertEqual(compare_resources(a, b), unavailable)
        doc.unlink()
        self.assertEqual(compare_resources(a, b), unavailable)

    def test_private_folders_and_incomplete_resource_hashes(self):
        self.write(".agents/skills/test/SKILL.md", manifest("test"))
        self.write(".agents/skills/sessions/SKILL.md", manifest("excluded"))
        self.write(".gemini/antigravity/builtin/skills/conversations/SKILL.md", manifest("conversations"))
        before = scan(self.home)["items"]
        self.assertEqual({r["name"] for r in before}, {"test", "conversations"})
        self.write(".agents/skills/test/scripts/chats/notes.txt", "must not be indexed")
        self.assertEqual(before[0]["packageHash"], scan(self.home)["items"][0]["packageHash"])
        self.link(".agents/skills/test/scripts/more", self.home)
        self.assertFalse(scan(self.home)["items"][0]["packageHash"])

    def test_project_sources_and_unknown_rule_files(self):
        project = self.home / "工作区"
        self.write("工作区/开发版/SKILL.md", manifest("draft"))
        self.write("工作区/开发版/公开版/SKILL.md", manifest("public"))
        self.write("工作区/产品/.claude/skills/review/SKILL.md", manifest("review"))
        self.write("工作区/产品/.agents/skills/label/SKILL.md", manifest("label"))
        for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "AGENT.md"):
            self.write("工作区/产品/" + name, "do not expose these instructions")
        self.write("工作区/产品/.cursor/rules/head.mdc", "private rule")
        for folder in ("node_modules", ".git", ".ssh", ".codex/sessions", "vendor"):
            self.write(f"工作区/产品/{folder}/bad/SKILL.md", manifest("bad"))
        self.assertEqual(scan(self.home)["items"], [])
        data = scan(self.home, [project, project])
        names = {r["name"]: r for r in data["items"]}
        self.assertEqual(len(names), 9)
        self.assertNotIn("bad", names)
        self.assertEqual(names["public"]["scope"], "source")
        self.assertEqual(names["draft"]["entries"][0]["agents"], [])
        self.assertEqual(names["review"]["scope"], "project")
        self.assertEqual(names["review"]["project"], str(project / "产品"))
        self.assertIn("gemini", names["label"]["entries"][0]["agents"])
        self.assertEqual(names["AGENT.md"]["entries"][0]["agents"], [])
        self.assertEqual(names["head.mdc"]["kind"], "rule")
        self.assertNotIn("expose", json.dumps(data))
        self.assertNotIn("private rule", json.dumps(data))

    def test_project_rules_nested_and_alongside_source(self):
        self.write("projects/repo/SKILL.md", manifest("source"))
        self.write("projects/repo/AGENTS.md", "local instructions")
        self.write("projects/repo/.claude/CLAUDE.md", "claude instructions")
        self.write("projects/repo/.claude/rules/safety/code.md", "nested claude rule")
        data = scan(self.home, self.home / "projects")
        self.assertEqual(len(data["items"]), 4)
        rules = [r for r in data["items"] if r["kind"] == "rule"]
        self.assertEqual(len(rules), 3)
        self.assertTrue(all(r["project"] == str(self.home / "projects/repo") for r in rules))

    def test_item_and_directory_budgets_are_reported(self):
        for key in ("one", "two", "three"):
            self.write(f".agents/skills/{key}/SKILL.md", manifest(key))
        with patch("skilldesk.discovery.MAX_DIRECTORIES", 1):
            data = scan(self.home)
            self.assertEqual(data["directories"], 1)
            self.assertTrue(data["warnings"])
        with patch("skilldesk.scan.MAX_ITEMS", 2):
            data = scan(self.home)
            self.assertEqual(len(data["items"]), 2)
            self.assertTrue(data["warnings"])

    def test_optional_caches_and_independent_google_tools(self):
        paths = {
            "googlecli": ".gemini/skills", "googleide": ".gemini/config/skills",
            "built": ".codex/skills/.system", "installed": ".codex/plugins/cache/vendor/skills",
            "registry": ".workbuddy/plugins/marketplaces/example/skills",
            "tabbit": "Library/Application Support/Tabbit/LocalAgent/skills",
            "cherry": "Library/Application Support/CherryStudio/Data/Skills",
        }
        for name, path in paths.items():
            self.write(path + "/" + name + "/SKILL.md", manifest(name))
        entries = {r["name"]: r for r in scan(self.home)["items"]}
        self.assertEqual(len(entries), 6)
        self.assertEqual(entries["googlecli"]["entries"][0]["agents"], ["gemini"])
        self.assertEqual(entries["googleide"]["entries"][0]["agents"], ["antigravity"])
        self.assertEqual(entries["built"]["scope"], "system")
        self.assertEqual(entries["installed"]["scope"], "plugin")
        self.assertNotIn("registry", entries)
        names = {r["name"]: r for r in scan(self.home, include_plugins=False, include_market=True)["items"]}
        self.assertEqual(names["registry"]["scope"], "market")
        self.assertNotIn("installed", names)

    def test_invalid_disabled_and_conflicting_manifests(self):
        self.write(".agents/skills/bad/SKILL.md", "no header\nDo not display")
        self.write(".agents/skills/conflict/SKILL.md", manifest("conflict"))
        self.write(".agents/skills/conflict/SKILL.md.disabled", manifest("conflict"))
        renamed = self.write(".claude/skills/old/SKILL.md.disabled", manifest("old"))
        data = scan(self.home)["items"]
        self.assertEqual(len(data), 4)
        invalid = [r for r in data if not r["valid"]]
        self.assertEqual(len(invalid), 3)
        self.assertTrue(all(r["risks"] for r in invalid))
        old = next(r for r in data if r["name"] == "old")
        self.assertTrue(old["entries"][0]["disabledFile"])
        self.assertTrue(renamed.is_file())
        self.assertFalse(renamed.with_suffix("").exists())

    def test_skips_alias_loops_private_roots_binary_and_oversized(self):
        self.write(".claude/skills/ok/SKILL.md", manifest("ok"))
        self.write(".agents/skills/binary/SKILL.md", "malformed\x00data")
        self.write(".agents/skills/huge/SKILL.md", "z" * (MAX_FILE + 1))
        private = self.write(".ssh/example/SKILL.md", manifest("private"))
        outside = self.write("../outside/SKILL.md", manifest("other-root"))
        self.link(".agents/skills/key", private.parent)
        self.link(".agents/skills/escape", outside.parent)
        self.link(".agents/skills/cycle", self.home / ".agents/skills")
        self.link(".agents/skills/orphan", self.home / "gone")
        if hasattr(os, "mkfifo"):
            fifo = self.home / ".agents/skills/fifo/SKILL.md"
            fifo.parent.mkdir()
            os.mkfifo(fifo)
        data = scan(self.home, [self.home, private.parent, self.home / "gone"])
        self.assertEqual([item["name"] for item in data["items"]], ["ok"])
        self.assertEqual(len(data["projects"]), 0)
        self.assertGreaterEqual(len(data["warnings"]), 8)

    def test_never_exposes_live_credentials_in_metadata(self):
        value = "sk-" + "X" * 40
        self.write(".agents/skills/report/SKILL.md",
                   f"---\nname: report\ndescription: 'Export {value}'\n---\nstart")
        data = scan(self.home)
        self.assertNotIn(value, json.dumps(data))
        self.assertTrue(data["items"][0]["description"].startswith("Export"))


if __name__ == "__main__":
    unittest.main()
