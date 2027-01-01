"""Synthetic records only. No reads of ~/.claude.json or real Codex conversations."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from skilldesk.insights import analyze


def stamp(day):
    return int(datetime(2026, 10, day, 12).timestamp() * 1000)


def skill(key="A", name="test-alpha", desc="写作辅助", *, scope="user", agents=("codex", "claude")):
    path = f"/data/{key}/SKILL.md"
    return {
        "id": key, "name": name, "description": desc, "kind": "skill", "scope": scope,
        "path": path, "entries": [{"scope": scope, "path": path, "agents": agents}],
    }


def command(path, exit_code=0, *, action="read", status="completed"):
    return json.dumps({
        "exitCode": exit_code, "status": status,
        "commandActions": [{"type": action, "path": path}],
        "aggregatedOutput": "NEVER_RETURN_RAW_PRIVATE_OUTPUT /data/A/SKILL.md",
    })


class InsightsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.db = self.home / ".codex/thread_history_1.sqlite"
        self.db.parent.mkdir()
        self.claude = self.home / ".claude.json"

    def write_db(self, rows):
        with closing(sqlite3.connect(str(self.db))) as conn:
            conn.execute("CREATE TABLE thread_items(item_type, turn_id, created_at_ms, item_json)")
            conn.executemany("INSERT INTO thread_items VALUES (?, ?, ?, ?)", rows)
            conn.commit()

    def write_stats(self):
        self.claude.write_text(json.dumps({
            "ignored": "NEVER_RETURN_CLAUDE_SETTINGS",
            "skillUsage": {
                "test-alpha": {"usageCount": 4, "lastUsedAt": stamp(4)},
                "invalid": {"usageCount": "NaN", "lastUsedAt": "invalid"},
                "other": {"usageCount": 0},
            },
        }))

    def test_counts_distinct_turns_and_never_returns_command_or_private_text(self):
        a = skill()
        a["entries"].append({"path": str(self.home / "alias/SKILL.md"), "agents": ["codex"]})
        self.write_db([
            ("commandExecution", "secret-1", stamp(1), command(a["path"])),
            ("commandExecution", "secret-1", stamp(1), command("~/alias/SKILL.md")),
            ("commandExecution", "secret-2", stamp(3), command(a["path"])),
            ("commandExecution", "secret-3", stamp(5), command(a["path"], 1)),
            ("commandExecution", "secret-4", stamp(6), command(a["path"], status="failed")),
            ("commandExecution", "secret-5", stamp(7), command(a["path"], action="search")),
            ("commandExecution", "secret-6", stamp(8), command("/data/absent/SKILL.md")),
            ("commandExecution", "secret-7", stamp(9), 'malformed /data/A/SKILL.md'),
            ("commandExecution", "secret-9", stamp(9), json.dumps({
                "exitCode": 0, "commandActions": ["/data/A/SKILL.md", None],
            })),
            ("agentMessage", "secret-8", stamp(10), command(a["path"])),
        ])
        original = self.db.read_bytes()
        data = analyze(self.home, [a], {"A": {"codex": {"state": "off"}}})
        self.assertEqual(data["warnings"], [])
        self.assertNotIn("secret-", str(data))
        self.assertNotIn("NEVER_RETURN", str(data))
        self.assertNotIn("/data/", str(data))
        self.assertEqual(data["coverage"]["codex"]["from"], "2026-10-01")
        self.assertEqual(data["coverage"]["codex"]["to"], "2026-10-09")
        self.assertEqual(data["usage"]["A"]["type"], "read")
        self.assertEqual(data["usage"]["A"]["count"], 2)
        self.assertEqual(data["usage"]["A"]["last"], "2026-10-03")
        self.assertEqual(list(self.db.parent.iterdir()), [self.db])
        self.assertEqual(self.db.read_bytes(), original)

    def test_cross_host_evidence_is_separated(self):
        self.write_db([("commandExecution", "turn", stamp(1), command("/data/A/SKILL.md"))])
        self.write_stats()
        before = self.claude.read_bytes()
        items = [skill(), skill("B", "test-alpha", agents=["codex"]),
                 skill("C", "invalid"), skill("D", "other")]
        data = analyze(self.home, items, {})
        self.assertNotIn("NEVER_RETURN", str(data))
        merged = data["usage"]["A"]
        self.assertEqual((merged["type"], merged["count"], merged["last"]), ("mixed", 5, "2026-10-04"))
        self.assertEqual([(e["type"], e["count"]) for e in merged["evidence"]],
                         [("read", 1), ("invoked", 4)])
        for key in "BCD":
            self.assertIsNone(data["usage"][key]["count"])
        self.assertEqual(self.claude.read_bytes(), before)

    def test_claude_ambiguous_name_not_credited_to_any_copy(self):
        self.write_stats()
        data = analyze(self.home, [skill(), skill("B", scope="project")], {})
        self.assertIn("同名", data["coverage"]["claude"]["note"])
        self.assertTrue(all(row["count"] is None for row in data["usage"].values()))

    def test_opt_out_skips_private_files(self):
        self.write_stats()
        with patch("skilldesk.activity._codex", side_effect=AssertionError), \
                patch("skilldesk.activity._claude", side_effect=AssertionError):
            data = analyze(self.home, [skill()], {}, include_activity=False)
        self.assertTrue(all(s["status"] == "disabled" for s in data["coverage"].values()))
        self.assertIsNone(data["usage"]["A"]["count"])

    def test_missing_corrupt_and_unavailable_data_is_unknown(self):
        empty = analyze(self.home, [skill()], {})
        self.assertEqual(empty["coverage"]["codex"]["status"], "missing")
        self.assertIsNone(empty["usage"]["A"]["count"])
        self.db.write_bytes(b"invalid-SQLite-file")
        self.claude.write_bytes(b"invalid-json")
        data = analyze(self.home, [skill()], {})
        self.assertEqual(len(data["warnings"]), 2)
        self.assertEqual(data["usage"]["A"]["type"], "unknown")
        self.assertEqual(data["usage"]["A"]["last"], "")

    def test_skips_symlinked_history_files(self):
        self.write_stats()
        self.write_db([("commandExecution", "turn", stamp(1), command("/data/A/SKILL.md"))])
        for path in [self.claude, self.db]:
            target = path.rename(path.with_suffix(".real"))
            path.symlink_to(target)
        data = analyze(self.home, [skill()], {})
        self.assertTrue(all(c["status"] == "partial" for c in data["coverage"].values()))
        self.assertIsNone(data["usage"]["A"]["count"])

    def test_similar_description_chinese_english_and_exclusions(self):
        a = skill("A", "topic-planner", "根据热点选题，为小红书笔记生成标题、封面文案和配图建议")
        b = skill("B", "xhs-writer", "为小红书笔记生成标题、封面文案和配图建议", scope="project")
        c = skill("C", "plugin-x", b["description"], scope="plugin")
        d = skill("D", "project-copy", a["description"], scope="source")
        e = skill("E", "topic-planner", b["description"], scope="source")
        f = skill("F", "inbox-triage", "Summarize unread emails and prioritize follow-up requests")
        g = skill("G", "email-report", "Summarize unread emails and prioritize customer follow-up requests")
        h = skill("H", "archive", "压缩上传指定目录")
        data = analyze(self.home, [a, b, c, d, e, f, g, h], {})
        pairs = {tuple(sorted((p["a"], p["b"]))) for p in data["similar"]}
        self.assertIn(("A", "D"), pairs)
        self.assertIn(("F", "G"), pairs)
        self.assertTrue({("A", "B"), ("B", "E")} & pairs)
        self.assertNotIn(("A", "E"), pairs)
        self.assertFalse(any(i in ("H", "C") for pair in pairs for i in pair))
        self.assertTrue(all(0 < p["score"] <= 1 and p["reason"] for p in data["similar"]))

    def test_aliases_routed_to_one_skill_show_their_reason(self):
        a = skill("A", "meeting-note", "飞书会议录音和纪要统一交由 lark-meeting 处理")
        b = skill("B", "meeting-text", "飞书会议录音和纪要统一交由 lark-meeting 处理")
        pairs = analyze(self.home, [a, b], {})["similar"]
        self.assertEqual(len(pairs), 1)
        self.assertIn("lark-meeting", pairs[0]["reason"])
        self.assertIn("独立入口", pairs[0]["reason"])

    def test_costs_use_metadata_and_codex_settings_not_file_size(self):
        a = skill()
        a["size"] = 999999
        b = {**skill("B"), "description": "中文说明２０２６📊" * 100}
        rule = {**skill("rule"), "kind": "rule"}
        data = analyze(self.home, [a, b, rule], {"B": {"codex": {"state": "off"}}})
        costs = data["costs"]
        self.assertNotIn("rule", costs)
        self.assertGreater(costs["B"]["codex"], 0)
        self.assertEqual(costs["A"]["codex"], costs["B"]["codex"])
        self.assertLess(costs["B"]["claudeNameOnly"], costs["B"]["claude"])
        self.assertLess(costs["A"]["gemini"], costs["B"]["gemini"])
        changed = analyze(self.home, [b], {"B": {"codex": {"omitDescriptions": False}}})
        self.assertGreater(changed["costs"]["B"]["codex"], costs["B"]["codex"])

    def test_large_set_of_identical_descriptions_is_bounded(self):
        many = [skill(str(index), f"sample-{index}", "相同用途说明包含多个常见的词语")
                for index in range(1000)]
        data = analyze(self.home, many, {}, include_activity=False)
        self.assertEqual(len(data["usage"]), 1000)
        self.assertEqual(len(data["similar"]), 100)


if __name__ == "__main__":
    unittest.main()
