"""Replacement previews use individual verified comparisons in a disposable library."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skilldesk.catalog import Catalog
from tests.test_lifecycle import fixture


class UpgradeWarnings(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory(prefix="shelf-reviews-")
        self.addCleanup(root.cleanup)
        guard = patch("skilldesk.evaluation.Codex", side_effect=AssertionError("no client allowed"))
        guard.start()
        self.addCleanup(guard.stop)
        self.db, key = fixture(Path(root.name).resolve())
        item = self.db.by_id[key]
        self.path = Path(item["path"])
        self.original = self.path.read_bytes()
        cases = [{"name": name, "prompt": f"Task {i}"} for i, name in enumerate(("退款", "审核", "归档"))]
        self.obj = self.copy("create", skillId=key, hash=item["hash"], cases=cases)
        self.edit()

    def copy(self, action, **payload):
        return self.db.request("eval-copy-" + action, payload)

    def ref(self):
        return {k: self.obj[k] for k in ("id", "revision")}

    def edit(self):
        self.obj = self.copy("save", **self.ref(), body=self.obj["body"] + "Rule.\n", choices=[[], [], []])

    def pair(self, judgments):
        # Assemble the normal packet locally without starting an evaluation worker.
        ev = self.db.evaluations
        connection = {"version": "local", "models": [{"name": "offline", "effort": "low"}]}
        plan = ev.copies.plan(dict(self.ref(), model="offline", indexes=list(judgments)), connection)
        report = ev.record_for(plan)
        report.update(state="completed", step="", finished=report["started"])
        for i, case in enumerate(report["cases"]):
            case.update(comparable=True, review=judgments[plan["pair"]["variants"][i]["index"]])
            for side in ("baseline", "withSkill"):
                case[side].update(state="done", loaded=True, submitted=True, isolated=True, verified=True,
                                  answer="Local answer", model="offline", thread=f"local-{i}-{side}")
        ev.reports.begin(report, plan)
        return report

    def preview(self, report):
        return self.copy("file-preview", **self.ref(), operation="apply", reportId=report["id"])

    def confirm(self, preview):
        return self.copy("file-confirm", token=preview["token"], confirm=True)

    def test_corrupt_counters_do_not_hide_a_review_or_claim_savings(self):
        report = self.pair({0: "worse"})
        report["cases"][0]["withSkill"]["usage"] = {"totalTokens": 20}
        for usage in (None, "missing", {"totalTokens": -5}, {"totalTokens": 8, "inputTokens": 9}):
            with self.subTest(usage=usage):
                report["cases"][0]["baseline"]["usage"] = usage
                self.db.evaluations.reports.save(report)
                proof = self.copy("open", id=self.obj["id"])["entries"][0]["tested"]
                self.assertEqual(proof["totals"], [None, 20])
                self.assertEqual(proof["review"], "worse")

    def test_separate_reviews_do_not_expand_single_report_scope(self):
        self.pair({2: "", 0: "worse"})
        selected = self.pair({1: "better"})
        preview = self.preview(selected)
        warnings = " ".join(preview["warnings"])
        self.assertIn("1 / 3", warnings)
        self.assertIn("第 1 题「退款」为「原版更好」", warnings)
        self.assertIn("第 3 题「归档」为「待人工复核」", warnings)
        self.assertNotIn("第 2 题", warnings)
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(self.confirm(preview)["status"], "applied")
        recovery = self.copy("file-preview", **self.ref(), operation="restore")
        self.assertNotIn("同版其他报告", " ".join(recovery["warnings"]))
        self.assertEqual(self.confirm(recovery)["status"], "restored")
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_only_latest_verified_result_for_each_question_and_version(self):
        self.pair({0: "worse", 2: "worse"})
        self.edit()
        self.pair({0: "worse"})
        self.pair({0: "invalid"})
        broken = self.pair({0: "better"})
        broken["cases"][0]["baseline"]["verified"] = False
        ev = self.db.evaluations
        ev.reports.save(broken)
        missing = self.pair({2: "worse"})
        ev.reports.inputs_path(missing["id"]).rename(self.db.data / "detached.json")
        warnings = " ".join(self.preview(self.pair({1: "same"}))["warnings"])
        self.assertIn("第 1 题「退款」为「无法判断」", warnings)
        self.assertNotIn("原版更好", warnings)
        self.assertNotIn("第 3 题", warnings)

    def test_evidence_beyond_history_page_is_not_lost_or_counted_twice(self):
        self.pair({0: "worse", 2: "invalid"})
        for _ in range(30):
            self.pair({1: "better"})
        selected = self.pair({2: "better", 1: "better"})
        warnings = " ".join(self.preview(selected)["warnings"])
        self.assertIn("2 / 3", warnings)
        self.assertEqual(warnings.count("同版其他报告"), 1)
        self.assertIn("第 1 题「退款」为「原版更好」", warnings)
        self.assertNotIn("无法判断", warnings)
        full = self.pair({0: "better", 1: "same", 2: "better"})
        complete = " ".join(self.preview(full)["warnings"])
        self.assertNotIn("同版其他报告", complete)
        self.assertNotIn("仅覆盖", complete)

    def test_other_window_cannot_change_reviews_between_preview_and_confirmation(self):
        other = self.pair({0: "better"})
        selected = self.pair({1: "better"})
        window = Catalog(self.db.home, self.db.data)
        for run, verdict in ((other, "worse"), (other, "invalid"), (selected, "same")):
            preview = self.preview(selected)
            window.request("eval-review", {"id": run["id"], "index": 0, "review": verdict})
            with self.assertRaisesRegex(ValueError, "重新预览"):
                self.confirm(preview)
            self.assertFalse(Path(preview["backup"]).exists())
            self.assertEqual(self.path.read_bytes(), self.original)

    def test_identical_warning_text_from_a_different_comparison_requires_new_preview(self):
        self.pair({2: "worse"})
        selected = self.pair({1: "better"})
        preview = self.preview(selected)
        self.pair({2: "worse"})
        with self.assertRaisesRegex(ValueError, "重新预览"):
            self.confirm(preview)
        self.assertEqual(preview["warnings"], self.preview(selected)["warnings"])
        self.assertFalse(Path(preview["backup"]).exists())
        self.assertEqual(self.path.read_bytes(), self.original)
