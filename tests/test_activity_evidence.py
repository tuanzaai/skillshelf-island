"""Reproduce local evidence with temporary scanned skills and a synthetic index."""

import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skilldesk.activity import read_activity
from skilldesk.demo import create_demo
from skilldesk.scan import scan


class ActivityEvidenceTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home / ".agents/skills/alpha"
        self.alias = self.home / ".codex/skills/alias"
        self.alias.parent.mkdir(parents=True)
        self.alias.symlink_to(self.root, target_is_directory=True)
        self.ref = self.root / "references/说明 文件.md"
        self.template = self.root / "templates/list.txt"
        self.body = self.root / "SKILL.md"
        self.write(self.body, "---\nname: alpha\ndescription: check\n---\nTest.\n")
        self.write(self.ref)
        self.write(self.template)
        self.db = self.home / ".codex/thread_history_1.sqlite"
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE thread_items(item_type,thread_id,turn_id,created_at_ms,item_json)")

    def write(self, path, value="DO_NOT_EXPOSE_FILE"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, "utf-8")

    def record(self, day, turn, *paths, thread="one", status="completed", code=0):
        row = {"commandActions": [{"type": "read", "path": str(p)} for p in paths],
               "exitCode": code, "status": status,
               "command": "DO_NOT_EXPOSE_COMMAND", "aggregatedOutput": "DO_NOT_EXPOSE_OUTPUT"}
        stamp = int(datetime(2026, 10, day, 12).timestamp() * 1000)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO thread_items VALUES ('commandExecution',?,?,?,?)",
                       ("DO_NOT_EXPOSE_THREAD" + thread, "DO_NOT_EXPOSE_TURN" + turn, stamp, json.dumps(row)))
            db.commit()

    def analyze(self):
        skills = scan(self.home, include_plugins=False)["items"]
        before = self.db.read_bytes()
        siblings = list(self.db.parent.iterdir())
        usage, coverage, warnings = read_activity(self.home, skills)
        self.assertNotIn("DO_NOT_EXPOSE", str((usage, coverage, warnings)))
        self.assertNotIn(str(self.home), str((usage, coverage, warnings)))
        self.assertEqual(before, self.db.read_bytes())
        self.assertCountEqual(siblings, self.db.parent.iterdir())
        self.assertEqual(warnings, [])
        rows = {Path(skill["path"]): usage[skill["id"]] for skill in skills}
        return rows, coverage["codex"]

    def test_both_is_intersection_of_turns_after_merging_aliases(self):
        self.record(1, "a", self.body, self.alias / "SKILL.md")
        self.record(2, "b", self.ref, self.template, self.ref)
        self.record(3, "c", self.alias / "SKILL.md")
        self.record(3, "c", "~/.codex/skills/alias/references/说明 文件.md", self.ref)
        self.record(5, "d", self.body, self.ref, status="failed")
        self.record(6, "e", self.ref, code=1)
        rows, coverage = self.analyze()
        self.assertEqual((coverage["from"], coverage["to"]), ("2026-10-01", "2026-10-06"))
        read, = rows[self.body]["evidence"]
        self.assertEqual(read["last"], "2026-10-03")
        self.assertEqual((read["bodyTurns"], read["referenceTurns"], read["bothTurns"], read["count"]),
                         (2, 2, 1, 3))
        self.assertEqual(read["references"], [
            {"path": "references/说明 文件.md", "count": 2, "last": "2026-10-03"},
            {"path": "templates/list.txt", "count": 1, "last": "2026-10-02"},
        ])

    def test_same_turn_id_in_two_threads_does_not_imply_both(self):
        self.record(1, "a", self.body)
        self.record(2, "a", self.ref, thread="two")
        rows, _ = self.analyze()
        read, = rows[self.body]["evidence"]
        self.assertEqual((read["bodyTurns"], read["referenceTurns"], read["bothTurns"], read["count"]),
                         (1, 1, 0, 2))

    def test_harmless_path_variants_keep_the_same_attribution(self):
        self.record(1, "a", str(self.root) + "/./SKILL.md", "~/.agents//skills/alpha/templates/list.txt")
        rows, _ = self.analyze()
        read, = rows[self.body]["evidence"]
        self.assertEqual((read["count"], read["bothTurns"]), (1, 1))

    def test_file_link_does_not_claim_neighbors_and_names_do_not_cross_paths(self):
        link = self.home / ".codex/skills/single-file"
        link.mkdir()
        (link / "SKILL.md").symlink_to(self.body)
        unrelated = link / "references/说明 文件.md"
        self.write(unrelated)
        duplicate = self.home / ".claude/skills/alpha"
        self.write(duplicate / "SKILL.md", self.body.read_text())
        self.write(duplicate / "templates/list.txt")
        self.record(1, "a", unrelated)
        self.record(2, "b", duplicate / "templates/list.txt")
        rows, _ = self.analyze()
        self.assertIsNone(rows[self.body]["count"])
        read, = rows[duplicate / "SKILL.md"]["evidence"]
        self.assertEqual((read["bodyTurns"], read["referenceTurns"], read["bothTurns"]), (0, 1, 0))

    def test_moved_unsafe_or_unlisted_material_is_not_evidence(self):
        target = self.home / "outside.md"
        self.write(target)
        soft = self.root / "references/link.md"
        hard = self.root / "references/hard.txt"
        soft.symlink_to(target)
        os.link(target, hard)
        nested = self.root / "references/more/nested.md"
        self.write(nested)
        script = self.root / "scripts/guide.md"
        self.write(script)
        private = self.root / "references/token-hiddencredentials.md"
        self.write(private)
        self.record(1, "a", soft, hard, nested, script, self.root / "references/fake.md",
                    private, "references/说明 文件.md", self.root / "scripts/../templates/list.txt")
        self.record(2, "b", self.ref)
        self.ref.rename(self.ref.with_name("moved.md"))
        rows, _ = self.analyze()
        self.assertEqual(rows[self.body], {"type": "unknown", "count": None, "last": "", "evidence": []})

    def test_ambiguous_manifest_and_partial_budget_do_not_suppress_body(self):
        self.record(1, "a", self.body)
        self.record(2, "b", self.ref)
        with patch("skilldesk.activity.MAX_REFERENCE_PATHS", 0):
            rows, coverage = self.analyze()
        self.assertEqual(coverage["status"], "partial")
        self.assertEqual(rows[self.body]["count"], 1)
        self.assertEqual(rows[self.body]["evidence"][0]["references"], [])
        self.write(self.root / "SKILL.md.disabled", self.body.read_text())
        rows, _ = self.analyze()
        self.assertEqual(rows[self.body]["count"], 1)
        self.assertIsNone(rows[self.root / "SKILL.md.disabled"]["count"])

    def test_empty_or_pending_index_is_partial(self):
        rows, coverage = self.analyze()
        self.assertIsNone(rows[self.body]["count"])
        self.assertEqual(coverage["status"], "partial")
        self.record(1, "a", self.body)
        wal = Path(str(self.db) + "-wal")
        self.write(wal)
        rows, coverage = self.analyze()
        self.assertEqual((coverage["status"], rows[self.body]["count"]), ("partial", 1))
        self.assertIn("写回", coverage["note"])
        self.assertEqual(wal.read_text(), "DO_NOT_EXPOSE_FILE")

    def test_mixed_directory_over_limit_or_linked_is_incomplete(self):
        self.record(1, "a", self.body)
        self.record(2, "b", self.template)
        for n in range(64):
            self.write(self.ref.parent / f"ignore{n}.bin")
        rows, coverage = self.analyze()
        self.assertEqual((coverage["status"], rows[self.body]["count"]), ("partial", 2))
        self.assertIn("上限", coverage["note"])
        target = self.home / "other"
        self.template.parent.rename(target)
        self.template.parent.symlink_to(target, target_is_directory=True)
        rows, coverage = self.analyze()
        self.assertEqual((coverage["status"], rows[self.body]["count"]), ("partial", 1))

    def test_demo_has_read_examples_but_no_writes_during_analysis(self):
        demo = create_demo(self.home / "isolated", read_only=True)
        snapshot = demo.snapshot()
        examples = {}
        for item in snapshot["items"]:
            for read in snapshot["usage"].get(item["id"], {}).get("evidence", []):
                if read["agent"] == "codex":
                    examples[item["name"]] = (read["bodyTurns"], read["referenceTurns"], read["bothTurns"])
                    if item["name"] == "product-prd":
                        self.assertEqual([(r["path"], r["count"]) for r in read["references"]],
                                         [("references/brief.md", 2), ("references/product.md", 1)])
        self.assertEqual(examples, {"product-prd": (2, 2, 1), "model-eval": (0, 1, 0),
                                    "review-notes": (1, 0, 0)})
        self.assertFalse(demo.data.exists())
