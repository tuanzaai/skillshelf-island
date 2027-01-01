"""Offline value judgements, coverage and queue ordering in a disposable home."""
from datetime import date, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skilldesk.catalog import Catalog
from skilldesk.demo import create_demo
from skilldesk.eval_inputs import preview
from skilldesk.evaluation import Evaluations, Reports
from skilldesk.lifecycle import comparison_issue
from skilldesk.maintenance import PAIR, PROPOSAL


def fixture(root, read_only=False):
    home = root / "home"
    entry = home / ".agents/skills/brief/SKILL.md"
    entry.parent.mkdir(parents=True)
    entry.write_text("---\nname: brief\ndescription: example\n---\nDescribe a plan.\n")
    catalog = Catalog(home, root / "data", read_only=read_only)
    key = catalog.snapshot()["items"][0]["id"]
    return catalog, key


def record(catalog, key, grades=("better", "better"), model="offline", mode="attached", legacy=False):
    plan = preview(catalog, {"skillId": key, "mode": mode, "model": model,
                             "cases": [{"prompt": f"test {i}"} for i in range(len(grades))]},
                   {"models": [{"name": model, "effort": "low"}], "version": "local"})
    report = Evaluations(catalog).record_for(plan)
    report.update(state="completed", finished=report["started"], step="", error="")
    for i, (case, grade) in enumerate(zip(report["cases"], grades)):
        case.update(comparable=True, review=grade)
        for side in ("baseline", "withSkill"):
            case[side].update(state="done", loaded=side == "withSkill", model=model,
                              provider="openai", thread=f"local-{i}-{side}", submitted=True,
                              answer="offline answer", isolated=True, verified=True,
                              usage={"totalTokens": 12})
    if legacy:
        report.pop("fingerprints", None)
    else:
        Reports(catalog.data).begin(report, plan)
    return report


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="shelf-value-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.catalog, self.key = fixture(self.root)
        self.store = Reports(self.catalog.data)

    def value(self, report=None):
        if report:
            self.store.save(report)
        return self.catalog.request("lifecycle", {})["byId"][self.key]

    def test_missing_reports_do_not_create_files_or_infer_disuse(self):
        row = self.value()
        self.assertEqual((row["status"], row["priority"], row["tokens"]), ("unknown", 3, None))
        self.assertFalse(self.catalog.data.exists())
        self.assertIsNone(self.catalog.evaluations)

    def test_review_outcomes_including_invalid_and_pending(self):
        report = record(self.catalog, self.key)
        for grades, verdict, category in [
                (("better", "better"), "keep", "keep"),
                (("worse", "worse"), "inspect", "retest"),
                (("better", "worse"), "mixed", "retest"),
                (("same", "same"), "mixed", "retest"),
                (("better", "invalid"), "invalid", "retest"),
                (("better", ""), "pending", "review")]:
            with self.subTest(grades=grades):
                for c, grade in zip(report["cases"], grades):
                    c["review"] = grade
                row = self.value(report)
                self.assertEqual(row["category"], category)
                self.assertEqual(row["reports"][0]["verdict"], verdict)
                self.assertEqual(row["reports"][0]["reviewed"], sum(map(bool, grades)))

    def test_models_modes_and_repeated_single_questions_are_not_pooled(self):
        for model in ("one", "two"):
            row = self.value(record(self.catalog, self.key, ["better"], model))
            self.assertEqual(row["category"], "retest")
            self.assertIn("单题", row["title"])
        row = self.value(record(self.catalog, self.key, model="one"))
        self.assertEqual(row["category"], "keep")
        row = self.value(record(self.catalog, self.key, ["worse", "worse"], "two", "optional"))
        self.assertEqual((row["status"], row["category"]), ("mixed", "retest"))
        self.assertEqual({r["model"] for r in row["reports"]}, {"one", "two"})
        self.assertEqual(row["tokens"], 144)

    def test_loading_receipts_and_duplicate_tasks_must_be_verified(self):
        report = record(self.catalog, self.key, mode="optional")
        first, second = report["cases"]
        for data, changes in [(report, {"tasks": 1}), (report, {"protocol": "other"}),
                              (second, {"prompt": first["prompt"]}),
                              (second["withSkill"], {"loaded": False}),
                              (first["baseline"], {"loaded": True}),
                              (first["baseline"], {"answer": ""}),
                              (first["baseline"], {"rerouted": True})]:
            with self.subTest(changes=changes), patch.dict(data, changes):
                self.assertEqual(self.value(report)["status"], "incomplete")

    def test_old_and_unreadable_material_cannot_support_keep(self):
        report = record(self.catalog, self.key)
        self.assertEqual(self.value(report)["category"], "keep")
        entry = Path(self.catalog.by_id[self.key]["path"])
        entry.write_text(entry.read_text() + "New text.")
        self.assertEqual(self.value()["status"], "unverified")
        self.catalog.request("refresh", {})
        self.assertEqual(self.value()["status"], "old")
        self.assertEqual(self.value()["tokens"], 48)

    def test_pair_and_rewrite_are_not_standard_evidence(self):
        report = record(self.catalog, self.key, ["better"])
        report["cases"][0]["baseline"]["loaded"] = True
        report.update(protocol=PAIR, pair={"changed": False, "variants": [{"index": 0}]})
        self.assertEqual(self.value(report)["status"], "attachment")
        report["pair"]["changed"] = True
        self.assertEqual(self.value(report)["status"], "pair")
        del report["pair"]
        report.update(protocol=PROPOSAL, proposal={"changed": True}, tasks=1)
        report["cases"][0]["baseline"] = {"state": "omitted"}
        row = self.value(report)
        self.assertEqual((row["status"], row["tasks"], row["tokens"]), ("proposal", 0, None))
        self.assertEqual(row["reports"][0]["tokens"], 12)

    def test_missing_negative_and_boolean_totals_and_interrupted_batches(self):
        report = record(self.catalog, self.key)
        first, second = report["cases"]
        first["baseline"]["usage"] = None
        first["withSkill"]["usage"] = {"totalTokens": True}
        second["baseline"]["usage"] = {"totalTokens": -1}
        row = self.value(report)
        self.assertEqual((row["receipts"], row["tasks"], row["tokens"]), (1, 4, 12))
        self.assertEqual((row["status"], row["category"]), ("unverified", "review"))
        for usage in ({"totalTokens": 1, "inputTokens": 2},
                      {"totalTokens": 4, "inputTokens": 1, "cachedInputTokens": 2},
                      {"totalTokens": 4, "outputTokens": 2, "reasoningOutputTokens": 3}):
            with patch.dict(second["withSkill"], usage=usage):
                self.assertIsNone(self.value(report)["tokens"])
        second["withSkill"]["usage"] = {"totalTokens": 0}
        self.assertEqual(self.value(report)["tokens"], 0)
        report["state"] = "interrupted"
        second["withSkill"] = {"state": "skipped"}
        row = self.value(report)
        self.assertEqual((row["priority"], row["category"]), (1, "execution"))
        self.assertEqual((row["receipts"], row["tasks"], row["tokens"]), (0, 3, None))

    def test_budget_discloses_limit_and_omits_earlier_reports(self):
        with patch("skilldesk.lifecycle.MAX_REPORTS", 1):
            self.value(record(self.catalog, self.key))
            newer = record(self.catalog, self.key, ["same"])
            row = self.value(newer)
            self.assertEqual(row["reportId"], newer["id"])
            self.assertEqual(row["tokens"], 24)
            self.assertIn("最近 1 份", self.catalog.request("lifecycle", {})["note"])
        with patch("skilldesk.lifecycle.MAX_BYTES", 1):
            self.assertEqual(self.value()["status"], "unknown")
            self.assertIn("上限", self.catalog.request("lifecycle", {})["note"])

    def test_queue_health_and_duplicates_never_change_switches(self):
        demo = create_demo(self.root / "demo")
        snap = demo.snapshot()
        rows = demo.request("lifecycle", {})["byId"]
        self.assertEqual(rows.keys(), snap["usage"].keys())
        first = next(x["id"] for x in snap["items"] if x["name"] == "review-notes")
        self.assertEqual((rows[first]["priority"], rows[first]["category"]), (1, "health"))
        self.assertIn("路径", rows[first]["actionTitle"])
        self.assertNotIn("证据不足", " ".join(v["actionTitle"] for v in rows.values()))
        prds = [x["id"] for x in snap["items"] if x["name"] == "product-prd"]
        self.assertEqual(rows[prds[0]]["otherId"], prds[1])
        before = {p: p.read_bytes() for p in demo.home.rglob("*") if p.is_file()}
        for attrs in ({"intent": "archive", "rememberIntent": True}, {"later": True}, {"undoIntent": True}):
            demo.request("annotate", {"id": first, "value": attrs})
        self.assertEqual(demo.annotations[first]["laterUntil"], (date.today() + timedelta(days=7)).isoformat())
        self.assertEqual(demo.annotations[first]["intent"], "")
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        self.assertEqual(demo.snapshot()["history"], [])

    def test_same_name_does_not_bury_an_interrupted_or_pending_review(self):
        report = record(self.catalog, self.key, grades=["better", ""])
        peer = self.catalog.home / ".codex/skills/brief/SKILL.md"
        peer.parent.mkdir(parents=True)
        peer.write_bytes(Path(self.catalog.by_id[self.key]["path"]).read_bytes())
        self.catalog.request("refresh", {})
        for state, category, priority in [("failed", "execution", 1), ("completed", "review", 2)]:
            report["state"] = state
            row = self.value(report)
            self.assertTrue(row["otherId"])
            self.assertEqual(row["actionReportId"], report["id"])
            self.assertEqual((row["category"], row["priority"]), (category, priority))

    def test_damaged_inputs_block_both_positive_and_negative_verdicts(self):
        for grade in ("better", "worse"):
            with self.subTest(grade=grade):
                report = record(self.catalog, self.key, [grade, grade])
                inputs = self.store.inputs_path(report["id"])
                row = self.value()["reports"][0]
                self.assertEqual((row["status"], row["inputSource"]), ("current", "saved"))
                inputs.write_text('{"inputs":[],"common":["DO_NOT_DISCLOSE"]}')
                result = self.value()
                self.assertNotIn("DO_NOT_DISCLOSE", str(result))
                self.assertEqual(result["reports"][0]["inputSource"], "unavailable")
                self.assertEqual(result["status"], "unverified")
                self.assertEqual(result["category"], "review")
                self.assertEqual(result["reports"][0]["verdict"], "")
                self.assertEqual(result["reports"][0]["tokens"], 48)

    def test_snapshot_byte_limit_and_hard_link_do_not_fall_back(self):
        report = record(self.catalog, self.key)
        path = self.store.inputs_path(report["id"])
        allowed = self.store.path_for(report["id"]).stat().st_size + path.stat().st_size - 1
        with patch("skilldesk.lifecycle.MAX_BYTES", allowed), patch.object(
                Reports, "read_inputs", side_effect=AssertionError("over budget")):
            row = self.value()
            self.assertEqual((row["status"], row["reports"][0]["inputSource"]), ("unverified", "limited"))
        os.link(path, self.root / "alias")
        self.assertEqual(self.value()["status"], "unverified")

    def test_legacy_requires_matching_material_and_identity(self):
        report = record(self.catalog, self.key, legacy=True)
        row = self.value(report)
        self.assertEqual(row["reports"][0]["inputSource"], "reconstructed")
        self.assertEqual(row["category"], "keep")
        report["skill"]["description"] = "unconfirmed"
        self.assertEqual(self.value(report)["status"], "unverified")

    def test_only_a_live_directory_lock_keeps_pending_reports_running(self):
        report = record(self.catalog, self.key, [""])
        key = report["id"]
        report["cases"][0].update(baseline={"state": "running", "submitted": True},
                                  withSkill={"state": "queued"}, comparable=False)
        fresh = Catalog(self.catalog.home, self.catalog.data, read_only=True)
        path = self.store.path_for(key)

        def check(expected):
            row = fresh.request("lifecycle", {})["byId"][self.key]
            self.assertEqual(row["reports"][0]["state"], expected)
            self.assertEqual(fresh.request("eval-status", {})["latest"]["state"], expected)
            self.assertEqual(fresh.request("eval-report", {"id": key})["state"], expected)
            self.assertEqual(row["reports"][0]["tasks"], 1)
            self.assertIsNone(row["tokens"])
            return row

        for state in ("running", "stopping"):
            report["state"] = state
            self.store.save(report)
            before = path.read_bytes(), path.stat().st_mtime_ns
            with self.store.exclusive():
                self.assertEqual(check(state)["title"], "尚未结束")
            for _ in range(2):
                row = check("interrupted")
                self.assertEqual((row["category"], row["actionTitle"]), ("execution", "评测已中断"))
                self.assertNotIn("进度", row["reason"])
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)

    def test_comparison_requires_every_receipt_and_independent_threads(self):
        report = record(self.catalog, self.key)
        self.assertEqual(comparison_issue(report), "")
        with patch.object(Reports, "verified_case", return_value=False):
            self.assertEqual(self.value()["status"], "incomplete")
        first, second = report["cases"]
        second["withSkill"]["thread"] = first["baseline"]["thread"]
        self.assertIn("复用", comparison_issue(report))
        self.assertNotEqual(self.value(report)["category"], "keep")
