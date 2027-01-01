"""Cross-check lifecycle evidence against adversarial local fixtures, with no model calls."""
from contextlib import closing
from datetime import date
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skilldesk.catalog import Catalog
from skilldesk.eval_inputs import preview
from skilldesk.evaluation import Evaluations


PRIVATE = "SYNTHETIC_PRIVATE_"


def contents(root):
    return {p.relative_to(root): p.readlink() if p.is_symlink() else p.read_bytes()
            for p in root.rglob("*") if p.is_symlink() or p.is_file()}


class LifecycleReview(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="lifecycle-review-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.data = self.root / "data"
        self.entry = self.home / ".agents/skills/ledger/SKILL.md"
        self.ref = self.entry.parent / "references/rule.md"
        self.ref.parent.mkdir(parents=True)
        self.ref.write_text(PRIVATE + "REFERENCE")
        self.entry.write_text("---\nname: ledger\ndescription: test\n---\n"
                              "Read references/rule.md.\n" + PRIVATE + "BODY")
        self.catalog = Catalog(self.home, self.data)
        self.key = self.catalog.snapshot()["items"][0]["id"]
        blocked = patch("skilldesk.evaluation.Codex", side_effect=AssertionError("no client allowed"))
        blocked.start()
        self.addCleanup(blocked.stop)

    def report(self):
        # Only build the local envelope. The task runner and host are never started.
        plan = preview(self.catalog, {
            "skillId": self.key, "mode": "attached", "files": ["references/rule.md"], "model": "sample",
            "cases": [{"prompt": PRIVATE + f"PROMPT{i}"} for i in range(2)],
        }, {"models": [{"name": "sample", "effort": "low"}], "version": "offline"})
        ev = Evaluations(self.catalog)
        report = ev.record_for(plan)
        report.update(state="completed", finished=report["started"], step="", error="")
        for i, case in enumerate(report["cases"]):
            case.update(comparable=True, review="better", note=PRIVATE + "NOTE")
            for side in ("baseline", "withSkill"):
                case[side].update(state="done", submitted=True, isolated=True, verified=True,
                                  thread=PRIVATE + f"THREAD{i}{side}", turn=PRIVATE + f"TURN{i}{side}",
                                  model="sample", provider="openai", loaded=side == "withSkill",
                                  usage={"totalTokens": 31}, answer=PRIVATE + "ANSWER")
        ev.reports.begin(report, plan)
        return ev.reports, report

    def row(self, catalog=None):
        response = (catalog or self.catalog).request("lifecycle", {})
        self.assertNotIn(PRIVATE, json.dumps(response))
        return response["byId"][self.key]

    def test_same_hash_different_entry_and_changed_attachment(self):
        self.report()
        duplicate = self.home / ".codex/skills/ledger/SKILL.md"
        duplicate.parent.mkdir(parents=True)
        duplicate.write_bytes(self.entry.read_bytes())
        items = self.catalog.request("refresh", {})["items"]
        other = next(x["id"] for x in items if x["path"] == str(duplicate))
        self.assertEqual(self.row()["reports"][0]["status"], "current")
        self.assertFalse(self.catalog.request("lifecycle", {})["byId"][other]["reports"])
        self.ref.write_text(PRIVATE + "CHANGED")
        self.assertNotEqual(self.row()["reports"][0]["status"], "current")

    def test_fingerprints_alone_prevent_fallback_to_legacy_evidence(self):
        store, report = self.report()
        self.assertEqual(self.row()["category"], "keep")
        self.assertIn("references/rule.md", report["fingerprints"])
        del report["inputDigest"]
        store.inputs_path(report["id"]).rename(self.root / "detached-input.json")
        store.save(report)
        self.assert_unavailable_snapshot()

    def assert_unavailable_snapshot(self):
        before = contents(self.root)
        row = self.row()
        self.assertEqual((row["status"], row["tokens"]), ("unverified", 124))
        self.assertEqual(row["reports"][0]["inputSource"], "unavailable")
        self.assertNotEqual(row["category"], "keep")
        self.assertEqual(contents(self.root), before)

    def test_even_an_identical_input_snapshot_cannot_be_followed_through_a_link(self):
        store, report = self.report()
        self.assertEqual(self.row()["category"], "keep")
        path = store.inputs_path(report["id"])
        outside = path.rename(self.root / "elsewhere.json")
        for link in (os.symlink, os.link):
            with self.subTest(link=link.__name__):
                link(outside, path)
                self.assert_unavailable_snapshot()
                path.rename(self.root / link.__name__)

    def test_comparable_flag_does_not_override_missing_or_conflicting_receipts(self):
        store, report = self.report()
        row = report["cases"][1]["withSkill"]
        for patch_data in ({"model": "other"}, {"verified": False}, {"isolated": False}, {"submitted": False},
                           {"loaded": False}, {"thread": report["cases"][1]["baseline"]["thread"]}):
            with self.subTest(changes=patch_data), patch.dict(row, patch_data):
                store.save(report)
                self.assertNotEqual(self.row()["reports"][0]["status"], "current")

    def test_new_action_opens_its_own_report_even_if_an_older_verdict_exists(self):
        _, older = self.report()
        store, latest = self.report()
        latest["cases"][1]["review"] = ""
        for state, category in (("completed", "review"), ("failed", "execution")):
            with self.subTest(state=state):
                latest["state"] = state
                store.save(latest)
                entry = self.row()
                self.assertEqual(entry["category"], category)
                self.assertEqual(entry["reportId"], older["id"])
                self.assertEqual(entry["actionReportId"], latest["id"])

    def test_partial_usage_is_not_a_final_receipt(self):
        store, report = self.report()
        report["state"] = "stopped"
        case = report["cases"][1]
        case.update(comparable=False, review="")
        case["baseline"] = {"state": "skipped"}
        case["withSkill"].update(state="stopped", usage={"totalTokens": 999})
        store.save(report)
        entry = self.row()
        for summary in (entry, entry["reports"][0]):
            self.assertEqual((summary["tasks"], summary["receipts"], summary["tokens"]), (3, 2, 62))

    def test_corrupt_or_linked_report_does_not_hide_or_duplicate_a_valid_one(self):
        store, report = self.report()
        damaged = store.path / "1900000000000000001-aaaaaaaaaaaa.json"
        damaged.write_text("{" + PRIVATE)
        alias = store.path / "1900000000000000002-bbbbbbbbbbbb.json"
        outside = self.root / "outside.json"
        outside.write_text(json.dumps({**report, "id": alias.stem}))
        alias.symlink_to(outside)
        before = contents(self.root)
        result = self.row()
        self.assertEqual([r["id"] for r in result["reports"]], [report["id"]])
        self.assertEqual(result["tokens"], 124)
        self.assertEqual(contents(self.root), before)

    def test_read_only_reports_and_sample_isolation(self):
        self.report()
        before = contents(self.root)
        readonly = Catalog(self.home, self.data, read_only=True)
        self.assertEqual(self.row(readonly)["tokens"], 124)
        sample = Catalog(self.home, self.root / "sample", demo=True)
        self.assertIsNone(self.row(sample)["tokens"])
        for value in ({"later": True}, {"intent": "archive", "rememberIntent": True}, {"undoIntent": True}):
            with self.assertRaises(ValueError):
                readonly.request("annotate", {"id": self.key, "value": value})
        self.assertEqual(contents(self.root), before)

    def test_undo_keeps_notes_and_deferral_across_restart_without_touching_skills(self):
        before = contents(self.home)

        def mark(client, **value):
            return client.request("annotate", {"id": self.key, "value": value})["annotations"][self.key]

        mark(self.catalog, intent="regular", note="original")
        mark(self.catalog, intent="reserve", rememberIntent=True)
        mark(self.catalog, later=True, note="updated")
        newer = Catalog(self.home, self.data)
        result = mark(newer, undoIntent=True)
        self.assertEqual((result["intent"], result["note"]), ("regular", "updated"))
        self.assertGreater(date.fromisoformat(result["laterUntil"]), date.today())
        with self.assertRaises(ValueError):
            mark(self.catalog, undoIntent=True)
        self.assertFalse(mark(newer, later=False).get("laterUntil"))
        mark(newer, intent="archive", rememberIntent=True)
        self.assertNotIn("previousIntent", mark(newer, intent="reserve"))
        self.assertEqual(contents(self.home), before)

    def test_only_valid_read_actions_are_counted(self):
        db = self.home / ".codex/thread_history_1.sqlite"
        db.parent.mkdir(exist_ok=True)
        event = {"exitCode": 0, "status": "completed", "command": PRIVATE + "COMMAND",
                 "commandActions": [{"type": "read", "path": str(self.entry)}]}
        variants = [("ok", {}), ("", {}), ("bad-code", {"exitCode": False}),
                    ("bad-action", {"commandActions": {"one": event["commandActions"][0]}}),
                    ("sibling", {"commandActions": [{"type": "read", "path":
                     str(self.entry.parent) + "-backup/references/rule.md"}]})]
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("CREATE TABLE thread_items(item_type, turn_id, created_at_ms, item_json)")
            conn.executemany("INSERT INTO thread_items VALUES ('commandExecution', ?, 1780000000000, ?)",
                             [(PRIVATE + turn if turn else "", json.dumps({**event, **patch_data}))
                              for turn, patch_data in variants])
            conn.commit()
        before = contents(self.home)
        usage = self.catalog.request("refresh", {})["usage"][self.key]
        self.assertNotIn(PRIVATE, str(usage))
        self.assertEqual(usage["count"], 1)
        self.assertEqual(contents(self.home), before)
