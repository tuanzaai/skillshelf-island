"""Isolated fixtures only; no installed agent, history or user setting is involved."""

import concurrent.futures
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from skilldesk import switches
from skilldesk.configio import CONFIGS, Config, tomllib
from skilldesk.scan import scan
from skilldesk.switches import Switchboard


class SwitchboardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.data = self.home / "data"
        self.board = Switchboard(self.home, self.data)
        self.cfg = {a: self.home / path for a, path in CONFIGS.items()}
        for path in self.cfg.values():
            path.parent.mkdir()
        self.shared = self.skill(".agents", "job-scout")
        self.claude = self.skill(".claude", "job-scout")
        self.refresh()

    def skill(self, folder, name, extra="", skill_name=None):
        file = self.home / folder / "skills" / name / "SKILL.md"
        file.parent.mkdir(parents=True)
        file.write_text(f"---\nname: {skill_name or name}\ndescription: Test fixture\n{extra}---\n")
        return file

    def refresh(self):
        self.items = scan(self.home, [self.home / "repo"] if (self.home / "repo").exists() else ())["items"]
        self.ids = {Path(it["path"]): it["id"] for it in self.items}

    def state(self, file, agent):
        return self.board.states(self.items)[self.ids[file]][agent]

    def change(self, file, agent, state="off"):
        return {"id": self.ids[file], "agent": agent, "state": state}

    def commit(self, *changes):
        edits = list(changes)
        token = self.board.preview(self.items, edits)["token"]
        return self.board.apply(self.items, edits, token)["backup"]

    def test_shared_directory_is_not_shared_platform_state(self):
        path = self.cfg["codex"]
        path.write_text(f'[[skills.config]]\npath = "{self.shared}"\nenabled = false\n')
        self.assertEqual(self.state(self.shared, "codex")["state"], "off")
        self.assertEqual(self.state(self.shared, "gemini")["state"], "on")
        self.assertEqual(self.state(self.claude, "claude")["state"], "on")
        original = self.shared.read_bytes()
        before = path.read_bytes()
        self.commit(self.change(self.shared, "gemini"))
        self.assertEqual(self.state(self.shared, "gemini")["state"], "off")
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(self.cfg["claude"].exists())
        self.assertEqual(self.shared.read_bytes(), original)

    def test_native_modes_round_trip_and_byte_exact_undo(self):
        self.cfg["codex"].write_bytes(
            b'# Keep this\r\nmodel = "example"\r\n[features]\r\nomit_skill_descriptions = false\r\n'
        )
        self.cfg["claude"].write_text('{\n  "env": {"OTHER":"not-to-be-returned"}\n}\n')
        original = {a: p.read_bytes() for a, p in self.cfg.items() if p.exists()}
        edits = [self.change(self.shared, "codex"), self.change(self.claude, "claude", "manual"),
                 self.change(self.shared, "gemini")]
        preview = self.board.preview(self.items, edits)
        self.assertNotIn("not-to-be-returned", json.dumps(preview))
        self.assertFalse(self.data.exists(), "preview should be read-only")
        self.assertFalse(self.state(self.shared, "codex")["omitDescriptions"])
        result = self.board.apply(self.items, edits, preview["token"])
        self.assertEqual(result["count"], 3)
        self.assertEqual(self.cfg["gemini"].stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.cfg["codex"].read_bytes().startswith(original["codex"]))
        self.assertIn('"env": {"OTHER":"not-to-be-returned"}', self.cfg["claude"].read_text())
        self.assertEqual(json.loads(self.cfg["claude"].read_text())["skillOverrides"],
                         {"job-scout": "user-invocable-only"})
        self.assertEqual(json.loads(self.cfg["gemini"].read_text()), {"skills": {"disabled": ["job-scout"]}})
        self.assertEqual(tomllib.loads(self.cfg["codex"].read_text())["skills"]["config"],
                         [{"path": str(self.shared), "enabled": False}])
        history = self.board.history()
        self.assertTrue(history[0]["canUndo"])
        self.assertEqual(history[0]["details"], [
            {"name": "job-scout", "agent": "codex", "before": "on", "after": "off"},
            {"name": "job-scout", "agent": "claude", "before": "on", "after": "manual"},
            {"name": "job-scout", "agent": "gemini", "before": "on", "after": "off"},
        ])
        self.assertNotIn(str(self.home), json.dumps(history))
        self.assertNotIn("not-to-be-returned", json.dumps(history))
        for path in (self.board.root / result["backup"]).iterdir():
            self.assertEqual(path.stat().st_mode & 0o077, 0)
        fresh = Switchboard(self.home, self.data)
        fresh.undo(result["backup"])
        self.assertFalse(fresh.history()[0]["canUndo"])
        self.assertFalse(self.cfg["gemini"].exists())
        self.assertEqual({a: self.cfg[a].read_bytes() for a in original}, original)

    def test_codex_last_match_keeps_name_rules_and_other_paths(self):
        path = self.cfg["codex"]
        other = self.skill(".codex", "alternative", skill_name="job-scout")
        self.refresh()
        path.write_text(f'[[skills.config]]\npath = "{self.shared}"\nenabled = true\n'
                        '[[skills.config]]\nname = "job-scout"\nenabled = false\n')
        self.assertEqual(self.state(self.shared, "codex")["state"], "off")
        self.commit(self.change(self.shared, "codex", "on"))
        self.assertEqual(self.state(other, "codex")["state"], "off")
        self.assertEqual(self.state(self.shared, "codex")["state"], "on")
        self.commit(self.change(self.shared, "codex"))
        self.assertEqual(len(tomllib.loads(path.read_text())["skills"]["config"]), 3)
        self.assertEqual(self.state(self.shared, "codex")["state"], "off")

    def test_codex_multiple_edits_preserve_comments(self):
        second = self.skill(".agents", "other")
        self.refresh()
        content = (f'[[skills.config]]\npath = "{self.shared}"\nenabled = false # note\n'
                   f'[[skills.config]] # keep\npath = "{second}"\nenabled = false\n'
                   '[other]\nenabled = false\n')
        self.cfg["codex"].write_text(content)
        self.commit(self.change(self.shared, "codex", "on"), self.change(second, "codex", "on"))
        self.assertEqual(self.cfg["codex"].read_text(), content.replace("false", "true", 2))

    def test_codex_manual_only_policy_unchanged(self):
        policy = self.shared.parent / "agents" / "openai.yaml"
        policy.parent.mkdir()
        policy.write_text("policy:\n  allow_implicit_invocation: false\n")
        self.refresh()
        self.assertEqual(self.state(self.shared, "codex")["state"], "manual")
        with self.assertRaises(ValueError):
            self.commit(self.change(self.shared, "codex", "on"))
        self.commit(self.change(self.shared, "codex"))
        self.commit(self.change(self.shared, "codex", "manual"))
        self.assertEqual(self.state(self.shared, "codex")["state"], "manual")
        self.assertIn("false", policy.read_text())

    def test_claude_manual_name_only_and_frontmatter(self):
        manual = self.skill(".claude", "manual", "disable-model-invocation: true\n")
        background = self.skill(".claude", "autofix", "user-invocable: false\n")
        self.refresh()
        self.assertEqual(self.state(manual, "claude")["state"], "manual")
        self.assertNotIn("manual", self.state(background, "claude")["options"])
        for mode in ("manual", "name-only", "off", "on"):
            self.commit(self.change(self.claude, "claude", mode))
            self.assertEqual(self.state(self.claude, "claude")["state"], mode)

    def test_gemini_case_insensitive_and_global_policy(self):
        path = self.cfg["gemini"]
        path.write_text('{"skills":{"enabled":true,"disabled":["Job-Scout","other"]},"ui":{}}')
        self.assertEqual(self.state(self.shared, "gemini")["state"], "off")
        self.commit(self.change(self.shared, "gemini", "on"))
        self.assertEqual(json.loads(path.read_text()), {"skills": {"enabled": True, "disabled": ["other"]}, "ui": {}})
        path.write_text('{"skills":{"enabled":false}}')
        self.assertFalse(self.state(self.shared, "gemini")["writable"])
        with self.assertRaises(ValueError):
            self.commit(self.change(self.shared, "gemini", "on"))

    def test_personal_switch_does_not_bypass_agent_policy(self):
        self.cfg["gemini"].write_text('{"admin":{"skills":{"enabled":false}}}')
        self.assertFalse(self.state(self.shared, "gemini")["writable"])
        for denied in ("Skill", "Skill(job-scout)", "Skill(job-scout *)"):
            self.cfg["claude"].write_text(json.dumps({"permissions": {"deny": [denied]}}))
            self.assertFalse(self.state(self.claude, "claude")["writable"])
        self.cfg["claude"].write_text('{"permissions":{"deny":["Skill(something-else)"]}}')
        self.assertTrue(self.state(self.claude, "claude")["writable"])

    def test_name_switches_handle_conflicts_and_projects(self):
        clashing = self.skill(".gemini", "job-scout")
        project = self.skill("repo/.claude", "job-scout")
        self.refresh()
        self.assertEqual(self.state(clashing, "gemini")["state"], "shadowed")
        self.assertTrue(self.state(self.shared, "gemini")["writable"])
        self.assertIn("副本", self.state(self.shared, "gemini")["reason"])
        self.assertIn("项目", self.state(self.claude, "claude")["reason"])
        edits = [self.change(self.shared, "gemini"), self.change(self.claude, "claude")]
        notes = " ".join(self.board.preview(self.items, edits)["warnings"])
        self.assertIn("副本", notes)
        self.assertIn("项目", notes)
        with self.assertRaises(ValueError):
            self.commit(self.change(project, "claude"))
        self.skill(".claude", "conflict", skill_name="job-scout")
        self.refresh()
        with self.assertRaises(ValueError):
            self.commit(self.change(self.claude, "claude"))

    def test_folder_links_are_resolved_and_never_renamed(self):
        target = self.home / "own-skill"
        self.shared.parent.rename(target)
        self.shared.parent.symlink_to(target, target_is_directory=True)
        actual = target / "SKILL.md"
        self.cfg["codex"].write_text(f'[[skills.config]]\npath = "{self.shared}"\nenabled = false\n')
        self.refresh()
        self.assertEqual(self.state(actual, "codex")["state"], "off")
        self.commit(self.change(actual, "codex", "on"))
        self.assertEqual(self.state(actual, "codex")["state"], "on")
        self.assertTrue(self.shared.parent.is_symlink())
        self.assertTrue(self.shared.samefile(actual))

    def test_read_only_scopes_and_disabled_files(self):
        cursor = self.skill(".cursor", "sample")
        system = self.skill(".codex/skills/.system", "builtin")
        rule = self.home / ".codex" / "AGENTS.md"
        rule.write_text("test")
        renamed = self.claude.rename(self.claude.with_name("SKILL.md.disabled"))
        self.refresh()
        for file, agent in ((cursor, "cursor"), (system, "codex"), (rule, "codex"), (renamed, "claude")):
            with self.subTest(file=file), self.assertRaises(ValueError):
                self.commit(self.change(file, agent))

    def test_malformed_and_ambiguous_configs_fail_closed(self):
        for agent, contents in [
            ("codex", "[[skills.config]]\nname='wrong'\npath='x'\nenabled=true"),
            ("codex", "invalid=^^secret"),
            ("codex", "features = []"),
            ("claude", '{"secret": "abc", "skillOverrides": false}'),
            ("claude", '{"permissions":false}'),
            ("claude", '{"secret": 1, "secret":2}'),
            ("gemini", '{"skills":{"disabled":"bad secret"}}'),
            ("gemini", '{"admin":{"skills":{"enabled":"true"}}}'),
        ]:
            with self.subTest(contents=contents):
                self.cfg[agent].write_text(contents)
                file = self.claude if agent == "claude" else self.shared
                self.assertFalse(self.state(file, agent)["writable"])
                with self.assertRaises(ValueError) as error:
                    self.commit(self.change(file, agent))
                self.assertNotIn("secret", str(error.exception))
                self.assertEqual(self.cfg[agent].read_text(), contents)

    def test_rejects_symlink_config_and_backups(self):
        target = self.home / "untouched"
        target.write_text("{}")
        self.cfg["gemini"].symlink_to(target)
        self.assertFalse(self.state(self.shared, "gemini")["writable"])
        with self.assertRaises(ValueError):
            self.commit(self.change(self.shared, "gemini"))
        self.data.mkdir()
        self.board.root.symlink_to(self.home, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.commit(self.change(self.shared, "codex"))
        self.assertEqual(target.read_text(), "{}")
        self.assertFalse(self.cfg["codex"].exists())

    def test_refuses_read_only_hardlinked_or_nonregular_settings(self):
        path = self.cfg["claude"]
        path.write_text("{}")
        path.chmod(0o400)
        self.assertFalse(self.state(self.claude, "claude")["writable"])
        path.chmod(0o600)
        os.link(path, self.home / "same-file")
        self.assertFalse(self.state(self.claude, "claude")["writable"])
        path.unlink()
        path.mkdir()
        self.assertFalse(self.state(self.claude, "claude")["writable"])
        path.rmdir()
        os.mkfifo(path)
        self.assertFalse(self.state(self.claude, "claude")["writable"])

    def test_codex_uneditable_layout_is_still_readable(self):
        path = self.cfg["codex"]
        path.write_text('skills.config = [{ name = "job-scout", enabled = false }]\n'
                        'features.omit_skill_descriptions = false\n')
        state = self.state(self.shared, "codex")
        self.assertEqual(state["state"], "off")
        self.assertFalse(state["writable"])
        self.assertFalse(state["omitDescriptions"])

    def test_large_batch_keeps_other_config_and_reuses_rules(self):
        path = self.cfg["codex"]
        path.write_text('# unrelated settings\nmodel = "demo"\n')
        names = [f"skill-{i}" for i in range(1000)]
        for mode in ("off", "on"):
            edits = {str(self.home / ".agents/skills" / n / "SKILL.md"): (n, mode) for n in names}
            contents = Config(self.home, "codex").render(edits).data
            self.assertTrue(contents.startswith(b'# unrelated settings\nmodel = "demo"\n'))
            path.write_bytes(contents)
            rules = tomllib.loads(path.read_text())["skills"]["config"]
            self.assertEqual(len(rules), 1000)
            self.assertTrue(all(r["enabled"] == (mode == "on") for r in rules))

    def test_preview_single_use_and_rejects_changed_selection(self):
        actions = [self.change(self.shared, "codex")]
        token = self.board.preview(self.items, actions)["token"]
        with self.assertRaises(ValueError):
            self.board.apply(self.items, [self.change(self.shared, "gemini")], token)
        with self.assertRaises(ValueError):
            self.board.apply(self.items, actions, token)
        self.assertFalse(any(p.exists() for p in self.cfg.values()))

    def test_config_or_skill_change_invalidates_preview(self):
        actions = [self.change(self.shared, "codex")]
        for target in (self.cfg["codex"], self.shared):
            token = self.board.preview(self.items, actions)["token"]
            with target.open("a") as f:
                f.write("# external change\n")
            with self.assertRaises(ValueError):
                self.board.apply(self.items, actions, token)
            self.assertNotIn("skills.config", self.cfg["codex"].read_text())

    def test_changed_skill_or_openai_policy_requires_a_rescan(self):
        actions = [self.change(self.shared, "codex")]
        self.shared.write_text(self.shared.read_text().replace("job-scout", "new-name"))
        with self.assertRaises(ValueError):
            self.board.preview(self.items, actions)
        self.refresh()
        policy = self.shared.parent / "agents" / "openai.yaml"
        policy.parent.mkdir()
        policy.write_text("policy:\n  allow_implicit_invocation: false\n")
        with self.assertRaises(ValueError):
            self.board.preview(self.items, actions)
        self.assertFalse(self.cfg["codex"].exists())

    def test_preview_expiration(self):
        actions = [self.change(self.shared, "codex")]
        with patch.object(switches.time, "monotonic", return_value=100):
            token = self.board.preview(self.items, actions)["token"]
        with patch.object(switches.time, "monotonic", return_value=701), self.assertRaises(ValueError):
            self.board.apply(self.items, actions, token)
        self.assertFalse(self.data.exists())

    def test_backup_may_not_overwrite_later_edits(self):
        key = self.commit(self.change(self.shared, "gemini"), self.change(self.shared, "codex"))
        self.cfg["codex"].write_text("external = true\n")
        self.assertFalse(self.board.history()[0]["canUndo"])
        with self.assertRaises(ValueError):
            self.board.undo(key)
        self.assertEqual(self.cfg["codex"].read_text(), "external = true\n")
        self.assertEqual(self.state(self.shared, "gemini")["state"], "off")

    def test_partial_external_revert_also_blocks_undo(self):
        key = self.commit(self.change(self.shared, "gemini"), self.change(self.shared, "codex"))
        self.cfg["codex"].unlink()
        self.assertFalse(self.board.history()[0]["canUndo"])
        with self.assertRaises(ValueError):
            self.board.undo(key)
        self.assertEqual(self.state(self.shared, "gemini")["state"], "off")

    def test_legacy_backups_without_details_can_still_be_undone(self):
        key = self.commit(self.change(self.shared, "gemini"))
        path = self.board.root / key / "meta.json"
        meta = json.loads(path.read_text())
        del meta["version"], meta["details"]
        path.write_text(json.dumps(meta))
        (path.parent / "committed").unlink()
        self.assertEqual(self.board.history()[0]["details"], [])
        self.board.undo(key)
        self.assertFalse(self.cfg["gemini"].exists())

    def test_interrupted_apply_recovers_only_records_that_were_written(self):
        key = self.commit(self.change(self.shared, "gemini"), self.change(self.shared, "codex"))
        (self.board.root / key / "committed").unlink()
        self.cfg["codex"].unlink()
        reopened = Switchboard(self.home, self.data)
        self.assertTrue(reopened.history()[0]["canUndo"])
        reopened.undo(key)
        self.assertFalse(self.cfg["gemini"].exists())
        self.assertFalse(self.cfg["codex"].exists())

    def test_backup_tamper_and_path_traversal_blocked(self):
        self.cfg["codex"].write_text("original = true\n")
        key = self.commit(self.change(self.shared, "codex"))
        (self.board.root / key / "codex").write_text("tampered = true")
        for name in (key, "../anything"):
            with self.assertRaises(ValueError):
                self.board.undo(name)
        self.assertEqual(self.state(self.shared, "codex")["state"], "off")

    def test_undo_must_follow_commit_order(self):
        first = self.commit(self.change(self.shared, "codex"))
        second = self.commit(self.change(self.claude, "claude"))
        with self.assertRaises(ValueError):
            self.board.undo(first)
        self.board.undo(second)
        self.board.undo(first)
        self.assertFalse(self.cfg["codex"].exists())
        self.assertFalse(self.cfg["claude"].exists())

    def test_rollback_when_second_write_fails(self):
        original = b'[unrelated]\nimportant = true\n'
        self.cfg["codex"].write_bytes(original)
        actual_replace = switches.replace

        def fail(path, old, new):
            if path == self.cfg["gemini"]:
                raise OSError("simulated")
            actual_replace(path, old, new)

        with patch.object(switches, "replace", side_effect=fail), self.assertRaises(ValueError):
            self.commit(self.change(self.shared, "codex"), self.change(self.shared, "gemini"))
        self.assertEqual(self.cfg["codex"].read_bytes(), original)
        self.assertFalse(self.cfg["gemini"].exists())
        self.assertFalse(any(row["canUndo"] for row in self.board.history()))

    def test_failure_to_record_undo_is_compensated(self):
        key = self.commit(self.change(self.shared, "gemini"), self.change(self.shared, "codex"))
        actual_replace = switches.replace

        def fail(path, old, new):
            if path.name == "undone":
                raise OSError("simulated")
            actual_replace(path, old, new)

        with patch.object(switches, "replace", side_effect=fail), self.assertRaises(ValueError):
            self.board.undo(key)
        self.assertEqual(self.state(self.shared, "gemini")["state"], "off")
        self.assertEqual(self.state(self.shared, "codex")["state"], "off")
        self.assertTrue(self.board.history()[0]["canUndo"])
        self.board.undo(key)

    def test_rollback_does_not_clobber_a_third_party_write(self):
        actual_replace = switches.replace

        def fail(path, old, new):
            if path == self.cfg["gemini"]:
                self.cfg["codex"].write_text('external = "saved"\n')
                raise OSError("simulated")
            actual_replace(path, old, new)

        with patch.object(switches, "replace", side_effect=fail), self.assertRaisesRegex(ValueError, "人工恢复"):
            self.commit(self.change(self.shared, "codex"), self.change(self.shared, "gemini"))
        self.assertEqual(self.cfg["codex"].read_text(), 'external = "saved"\n')
        self.assertFalse(self.board.history()[0]["canUndo"])

    def test_cross_instance_serialization(self):
        actions = [self.change(self.shared, "gemini")]
        boards = [self.board, Switchboard(self.home, self.data)]
        tokens = [s.preview(self.items, actions)["token"] for s in boards]

        def apply(n):
            try:
                return bool(boards[n].apply(self.items, actions, tokens[n]))
            except ValueError:
                return False

        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(apply, range(2))), 1)
        self.assertEqual(self.state(self.shared, "gemini")["state"], "off")
