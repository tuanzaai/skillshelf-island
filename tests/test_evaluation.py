"""Offline product and protocol tests. No real account, CPU inference or network."""
from copy import deepcopy
from pathlib import Path
import json
import tempfile
import time
import unittest
from unittest.mock import patch

from skilldesk.catalog import Catalog
from skilldesk.codex_eval import Codex, Failure, Stopped, _limits, _official, inputs, READER
from skilldesk.demo import create_demo
from skilldesk.eval_inputs import TRIAL, TRIAL_CASE
from skilldesk.evaluation import Reports


class TestClient:
    info = {"account": "private-identity", "version": "client-1", "windows": [{"used": 12}],
            "models": [{"name": "sample", "default": True, "effort": "low"}]}
    __test__ = False

    def __init__(self, calls, behavior, stop=None):
        self.calls, self.behavior, self.stop = calls, behavior, stop

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def probe(self):
        return deepcopy(self.info)

    def run_turn(self, plan, case, supply, out):
        self.calls.append((supply, inputs(case, supply, plan)))
        out.update(thread=str(len(self.calls)), model=plan["model"], loaded=supply, submitted=True, isolated=True,
                   verified=True, answer="待确认" if supply else "现在就办", usage={"totalTokens": 22})
        if self.behavior == "timeout" and len(self.calls) == 5:
            del out["answer"], out["usage"]
            out["partial"] = "前半段"
            raise Failure("等待超时")
        if self.behavior == "cancel":
            self.stop.wait(4)
            raise Stopped()
        if self.behavior == "fail" and supply:
            raise RuntimeError("SECRET: never echo arbitrary error messages")
        if self.behavior == "decline":
            out["loaded"] = False


class TestEvaluation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.skill = self.home / ".agents/skills/product-prd"
        self.skill.mkdir(parents=True)
        self.body = self.skill / "SKILL.md"
        self.body.write_text("---\nname: product-prd\ndescription: test\n---\nAPPROVED_BODY\n")
        for name in (".codex", ".gemini"):
            (self.home / name).mkdir()
        self.db = Catalog(self.home, self.root / "data")
        self.addCleanup(self.close)
        self.db.settings["activity"] = False
        self.key = self.db.snapshot()["items"][0]["id"]
        self.payload = {"skillId": self.key, "mode": "attached", "cases": [TRIAL_CASE], "model": "sample"}
        self.calls, self.behavior = [], ""
        stub = patch("skilldesk.evaluation.Codex", lambda home, stop=None: TestClient(self.calls, self.behavior, stop))
        stub.start()
        self.addCleanup(stub.stop)

    def close(self):
        if self.db.evaluations:
            self.db.evaluations.close()

    def request(self, action, **kwargs):
        return self.db.request("eval-" + action, kwargs)

    def plan(self):
        if not self.db.evaluations or not self.db.evaluations.ready:
            self.assertNotIn("account", self.request("connect"))
        return self.request("preview", **self.payload)

    def start(self, plan):
        return self.request("start", token=plan["token"], confirm=True)["id"]

    def report(self, key):
        self.db.evaluations.worker.join(4)
        self.assertFalse(self.db.evaluations.worker.is_alive())
        return self.request("report", id=key)

    def test_preview_is_local_exact_and_requires_single_confirmation(self):
        plan = self.plan()
        self.assertEqual(self.calls, [])
        self.assertEqual(plan["tasks"], 2)
        self.assertNotIn("account", plan)
        self.assertFalse(self.db.data.exists())
        for data in ({"confirm": False}, {"confirm": 1}, {"confirm": True, "newInput": "inject"}):
            with self.assertRaises(ValueError):
                self.request("start", token=plan["token"], **data)
        run = self.report(self.start(plan))
        self.assertEqual(run["state"], "completed", run)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[0][1][0]["text"], TRIAL_CASE["prompt"])
        self.assertIn("APPROVED_BODY", self.calls[1][1][0]["text"])
        self.assertNotIn(TRIAL_CASE["rubric"], self.calls[1][1][0]["text"])
        self.assertTrue(run["cases"][0]["comparable"])
        self.assertEqual(run["cases"][0]["withSkill"]["checks"], {"待确认": True, "核对完毕": False})
        with self.assertRaises(ValueError):
            self.start(plan)
        file = next((self.db.data / "evaluations").glob("*.json"))
        self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("private-identity", file.read_text())
        self.assertNotIn("APPROVED_BODY", file.read_text())
        self.assertNotIn(plan["token"], file.read_text())

    def test_modified_file_or_expired_previews_cannot_start(self):
        stale = self.plan()
        self.db.evaluations.ready = (time.monotonic() - 1, TestClient.info)
        with self.assertRaisesRegex(ValueError, "预览已失效"):
            self.start(stale)
        self.request("connect")
        plan = self.plan()
        self.body.write_text("file has changed")
        with self.assertRaises(ValueError):
            self.start(plan)
        self.assertEqual(self.calls, [])

    def test_material_change_after_preview_and_link_rejection(self):
        refs = self.skill / "references"
        refs.mkdir()
        (refs / "allowed.md").write_text("detail")
        (refs / "outside.md").symlink_to(self.body)
        (refs / "execute.sh").write_text("no")
        options = self.request("options", id=self.key)
        self.assertEqual(options["references"], ["references/allowed.md"])
        for path in ("../private", "references/outside.md", "references/execute.sh", "/etc/passwd"):
            self.payload["files"] = [path]
            with self.assertRaises(ValueError):
                self.plan()
        self.payload["files"] = options["references"]
        plan = self.plan()
        self.assertIn("detail", plan["material"])
        (refs / "allowed.md").write_text("new")
        with self.assertRaises(ValueError):
            self.start(plan)

    def test_prd_presets_and_local_task_only_no_grader_leak(self):
        d = self.skill / "evals/author"
        (d / "graders").mkdir(parents=True)
        (d / "prompt.md").write_text("---\nallowed_tools: [Shell]\n---\nLocal prompt")
        (d / "graders/check.md").write_text("---\ntype: llm\n---\nOnly for reviewer")
        cases = self.request("options", id=self.key)["presets"]
        self.assertEqual(len(cases), 4)
        self.assertEqual(cases[3]["prompt"], "Local prompt")
        self.assertEqual(cases[3]["rubric"], "Only for reviewer")
        self.payload["cases"] = cases[:3]
        report = self.report(self.start(self.plan()))
        self.assertEqual([c[0] for c in self.calls], [False, True, True, False, False, True])
        self.assertEqual(len(report["cases"]), 3)
        self.assertEqual(len(set(c[s]["thread"] for c in report["cases"] for s in ("baseline", "withSkill"))), 6)

    def test_bad_instructions_redacted_inputs_bounded(self):
        self.payload.update(cases=[{"prompt": "secret=onetimevalue " + "sk-" + "X" * 28}])
        self.assertNotIn("onetimevalue", self.plan()["cases"][0]["prompt"])
        self.assertTrue(self.plan()["masked"])
        for cases in ([], [TRIAL_CASE]*2, [{}], [TRIAL_CASE]*4, [{"prompt": "x"*3001}]):
            with self.assertRaises(ValueError):
                self.request("preview", **{**self.payload, "cases": cases})
        for key, bad in (("skillId", "../../x"), ("mode", "exec"), ("model", "unknown")):
            with self.assertRaises(ValueError):
                self.request("preview", **{**self.payload, key: bad})

    def test_demo_and_read_only_never_reach_client(self):
        demo = create_demo(self.root / "demo")
        ro = Catalog(self.home, self.root / "readonly", read_only=True)
        with patch("skilldesk.evaluation.Codex") as stub:
            for db in (demo, ro):
                for action in ("connect", "resume-preview", "start", "remove", "review", "stop"):
                    with self.assertRaises(ValueError):
                        db.request("eval-" + action, {"confirm": True})
            demo_key = next(x["id"] for x in demo.snapshot()["items"] if x["name"] == "product-prd")
            output = demo.request("eval-preview", {**self.payload, "skillId": demo_key})
            self.assertNotIn("token", output)
            stub.assert_not_called()

    def test_running_job_can_stop_and_prevents_another(self):
        self.behavior = "cancel"
        key = self.start(self.plan())
        for _ in range(100):
            if self.calls:
                break
            time.sleep(.01)
        self.assertTrue(self.request("status")["canStop"])
        self.assertTrue(self.db.request("library", {})["items"])
        with self.assertRaises(ValueError):
            self.request("connect")
        with self.assertRaises(ValueError):
            self.request("stop", id="wrong")
        self.request("stop", id=key)
        result = self.report(key)
        self.assertEqual(result["state"], "stopped")
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(result["cases"][0]["comparable"])

    def test_lock_across_windows_and_no_stale_records(self):
        self.behavior = "cancel"
        key = self.start(self.plan())
        other = Catalog(self.home, self.db.data)
        other.request("eval-connect", {})
        self.addCleanup(other.evaluations.close)
        extra = other.request("eval-preview", {**self.payload, "skillId": TRIAL})
        self.assertFalse(other.request("eval-status", {})["canStop"])
        with self.assertRaisesRegex(ValueError, "其他窗口"):
            other.request("eval-start", {"confirm": True, "token": extra["token"]})
        self.request("stop", id=key)
        self.assertEqual(self.report(key)["state"], "stopped")
        other.request("eval-remove", {"id": key, "confirm": True})
        self.assertIsNone(self.request("status")["latest"])
        with self.assertRaises(ValueError):
            self.request("report", id=key)

    def test_reference_needs_same_skill_text_prompt_and_method(self):
        first = self.report(self.start(self.plan()))
        prior = lambda row: self.request("previous", id=row["id"])
        self.assertFalse(prior(first))
        self.payload.update(mode="optional")
        self.assertFalse(prior(self.report(self.start(self.plan()))))
        self.payload.update(mode="attached", cases=[{"prompt": "other"}])
        self.assertFalse(prior(self.report(self.start(self.plan()))))
        self.payload["cases"] = [TRIAL_CASE]
        repeat = self.report(self.start(self.plan()))
        self.assertEqual(prior(repeat)["id"], first["id"])
        self.body.write_text(self.body.read_text() + "\nupdated")
        self.db.refresh()
        self.assertFalse(prior(self.report(self.start(self.plan()))))

    def test_history_paging_and_arguments(self):
        report = self.report(self.start(self.plan()))
        for i in range(31):
            self.db.evaluations.reports.save({**report, "id": f"1700000000000000000-{i:012x}"})
        page = self.request("history")
        self.assertEqual(len(page["records"]), 30)
        self.assertTrue(page["more"])
        end = self.request("history", before=page["records"][-1]["id"])
        self.assertFalse(end["more"])
        self.assertEqual(len(end["records"]), 2)
        self.assertEqual(len({x["id"] for x in page["records"] + end["records"]}), 32)
        with self.assertRaises(ValueError):
            self.request("history", before="bad")

    def test_failure_preserves_original_and_does_not_replay(self):
        self.behavior = "fail"
        self.payload["cases"] = [TRIAL_CASE, {"prompt": "second"}]
        report = self.report(self.start(self.plan()))
        self.assertEqual(report["state"], "failed")
        self.assertEqual(len(self.calls), 2)
        self.assertNotIn("SECRET", json.dumps(report))
        self.assertEqual(report["cases"][0]["baseline"]["answer"], "现在就办")
        self.assertEqual(report["cases"][1]["withSkill"]["state"], "skipped")

    def failed_batch(self, behavior="fail"):
        self.behavior = behavior
        self.payload.update(cases=[TRIAL_CASE, {"prompt": "second"}, {"prompt": "third"}])
        result = self.report(self.start(self.plan()))
        self.assertEqual(result["state"], "failed")
        self.behavior = ""
        return result

    def test_timeout_then_only_sixth_turn_can_resume_after_reopen(self):
        failed = self.failed_batch("timeout")
        key = failed["id"]
        first = self.request("review", id=key, index=0, review="better", note="首答")
        brief = self.request("status")["latest"]
        self.assertEqual((brief["submitted"], brief["done"], brief["remaining"]), (5, 4, 1))
        self.close()
        self.db = Catalog(self.home, self.db.data)
        self.db.settings["activity"] = False
        with self.assertRaisesRegex(ValueError, "先检查"):
            self.request("resume-preview", id=key)
        self.request("connect")
        draft = self.request("resume-preview", id=key)
        self.assertEqual(draft["jobs"], [(2, "withSkill")])
        self.assertEqual(draft["tasks"], 1)
        self.assertNotIn("revision", draft)
        self.assertNotIn("account", draft)
        self.assertNotIn("前半段", json.dumps(draft, ensure_ascii=False))
        self.assertEqual(self.request("report", id=key), first)
        self.assertEqual(len(self.calls), 5)
        with self.assertRaises(ValueError):
            self.request("start", token=draft["token"], confirm=False)
        self.assertEqual(self.start(draft), key)
        after = self.report(key)
        self.assertEqual(after["state"], "partial")
        self.assertEqual(after["tasks"], 6)
        self.assertEqual(after["started"], first["started"])
        self.assertEqual(after["cases"][:2], first["cases"][:2])
        self.assertEqual(after["cases"][2]["baseline"], first["cases"][2]["baseline"])
        self.assertFalse(after["cases"][2]["comparable"])
        self.assertEqual(after["resumptions"][0]["error"], first["error"])
        self.assertEqual(after["resumptions"][0]["jobs"], [[2, "withSkill"]])
        self.assertEqual(len(self.request("history")["records"]), 1)
        brief = self.request("status")["latest"]
        self.assertEqual((brief["submitted"], brief["done"], brief["remaining"]), (6, 5, 0))
        with self.assertRaises(ValueError):
            self.start(draft)
        with self.assertRaisesRegex(ValueError, "未发送"):
            self.request("resume-preview", id=key)
        self.assertEqual(len(self.calls), 6)
        self.assertTrue(self.calls[-1][0])
        self.assertTrue(self.calls[-1][1][0]["text"].endswith("third"))

    def test_resume_uses_original_order_and_shows_older_run_in_island(self):
        failed = self.failed_batch()
        self.payload.update(cases=[TRIAL_CASE])
        recent = self.report(self.start(self.plan()))
        self.assertEqual(self.request("status")["latest"]["id"], recent["id"])
        draft = self.request("resume-preview", id=failed["id"])
        self.assertEqual(draft["jobs"], [(1, "withSkill"), (1, "baseline"), (2, "baseline"), (2, "withSkill")])
        report = self.report(self.start(draft))
        self.assertEqual(report["cases"][0], failed["cases"][0])
        self.assertEqual([s for s, _ in self.calls[4:]], [True, False, False, True])
        self.assertEqual(len(self.calls), 8)
        self.assertEqual(self.request("status")["latest"]["id"], failed["id"])
        self.assertEqual(self.request("history")["records"][0]["id"], recent["id"])

    def test_new_preview_or_changed_record_invalidates_resume(self):
        key = self.failed_batch()["id"]
        for bad in ({"jobs": [[0, "baseline"]]}, {"cases": []}, {"model": "alt"}):
            with self.assertRaises(ValueError):
                self.request("resume-preview", id=key, **bad)
        stale = self.request("resume-preview", id=key)
        self.request("review", id=key, index=0, review="invalid", note="保留")
        with self.assertRaisesRegex(ValueError, "已更新"):
            self.start(stale)
        other = Catalog(self.home, self.db.data)
        other.settings["activity"] = False
        other.request("eval-connect", {})
        self.addCleanup(other.evaluations.close)
        stale = other.request("eval-resume-preview", {"id": key})
        live = self.request("resume-preview", id=key)
        after = self.report(self.start(live))
        self.assertEqual(after["cases"][0]["note"], "保留")
        with self.assertRaisesRegex(ValueError, "已更新"):
            other.request("eval-start", {"token": stale["token"], "confirm": True})
        self.assertEqual(len(self.calls), 6)

    def test_resume_rejects_changed_material_protocol_and_client(self):
        folder = self.skill / "references"
        folder.mkdir()
        ref = folder / "one.md"
        ref.write_text("orig")
        self.payload["files"] = ["references/one.md"]
        failed = self.failed_batch()
        key = failed["id"]
        draft = self.request("resume-preview", id=key)
        ref.write_text("changed")
        with self.assertRaisesRegex(ValueError, "已变化"):
            self.start(draft)
        with self.assertRaisesRegex(ValueError, "已变化"):
            self.request("resume-preview", id=key)
        ref.write_text("orig")
        for override in ({"protocol": "unknown"}, {"provider": "other"}, {"effort": "high"}, {"version": "2"}):
            self.db.evaluations.reports.save({**failed, **override})
            with self.assertRaisesRegex(ValueError, "已变化"):
                self.request("resume-preview", id=key)
        self.assertEqual(len(self.calls), 2)

    def test_orphaned_running_and_ambiguous_slots_are_never_replayed(self):
        obj = self.failed_batch()
        key = obj["id"]
        obj["state"] = "running"
        obj["cases"][0]["withSkill"] = {"state": "running"}
        obj["cases"][1]["withSkill"] = {"state": "skipped", "submitted": True}
        obj["cases"][1]["baseline"] = {"state": "skipped", "thread": "ambiguous"}
        obj["cases"][2]["baseline"] = {"state": "queued"}
        obj["cases"][2]["withSkill"] = {"state": "skipped", "usage": {}}
        self.db.evaluations.reports.save(obj)
        self.assertEqual(self.request("status")["latest"]["remaining"], 1)
        draft = self.request("resume-preview", id=key)
        self.assertEqual(draft["jobs"], [(2, "baseline")])
        result = self.report(self.start(draft))
        self.assertEqual(result["cases"][0]["withSkill"]["state"], "interrupted")
        self.assertEqual(result["cases"][1], obj["cases"][1])
        self.assertEqual(result["cases"][2]["baseline"]["state"], "done")
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.calls[-1][1][0]["text"], "third")

    def test_optional_not_loaded_cannot_be_rated_for_quality(self):
        self.behavior = "decline"
        self.payload.update(mode="optional")
        run = self.report(self.start(self.plan()))
        self.assertEqual(self.calls[0][1], self.calls[1][1])
        self.assertFalse(run["cases"][0]["comparable"])
        with self.assertRaises(ValueError):
            self.request("review", id=run["id"], index=0, review="better")

    def test_review_does_not_replace_original_and_record_can_be_removed(self):
        self.payload["skillId"] = TRIAL
        run = self.report(self.start(self.plan()))
        key = run["id"]
        reviewed = self.request("review", id=key, index=0, review="better", note="形式更准确")
        self.assertEqual(run["cases"][0]["baseline"], reviewed["cases"][0]["baseline"])
        self.assertEqual(self.request("history")["records"][0]["reviewed"], 1)
        fresh = Catalog(self.home, self.db.data)
        self.assertEqual(fresh.request("eval-report", {"id": key})["cases"][0]["review"], "better")
        for bad in (key, "../x"):
            with self.assertRaises(ValueError):
                self.request("remove", id=bad, confirm=bad != key)
        self.request("remove", id=key, confirm=True)
        self.assertEqual(self.request("history")["records"], [])

    def test_orphan_is_interrupted_and_no_automatic_replay(self):
        run = self.report(self.start(self.plan()))
        store = Reports(self.db.data)
        run["state"] = "running"
        store.save(run)
        self.assertEqual(store.history()[0]["state"], "interrupted")
        reviewed = self.request("review", id=run["id"], index=0, review="better")
        self.assertEqual(reviewed["state"], "interrupted")
        self.assertEqual(len(self.calls), 2)

    def test_swapped_account_and_model_block_before_turn(self):
        for values in ({"account": "other"}, {"models": []}, {"version": "new"}):
            plan = self.plan()
            with patch.dict(TestClient.info, values):
                report = self.report(self.start(plan))
                self.assertEqual(report["state"], "failed")
        self.assertEqual(self.calls, [])


    def test_cancel_invalidates_only_matching_preview_and_never_touches_disk(self):
        replaced = self.plan()
        current = self.plan()
        self.assertFalse(self.request("cancel", token=replaced["token"])["cancelled"])
        self.assertFalse(self.request("cancel", token="旧")["cancelled"])
        self.assertTrue(self.request("cancel", token=current["token"])["cancelled"])
        for plan in (current, replaced):
            with self.assertRaisesRegex(ValueError, "失效"):
                self.start(plan)
        self.assertEqual(self.calls, [])
        self.assertFalse(self.db.data.exists())

    def test_history_keeps_exact_input_and_optional_tool_separate_from_delivery(self):
        self.payload.update(mode="optional")
        self.behavior = "decline"
        plan = self.plan()
        left, right = plan["inputs"]
        self.assertEqual(left["text"], right["text"])
        self.assertEqual(left["material"], "")
        self.assertIsNone(left["toolSpec"])
        self.assertNotIn("APPROVED_BODY", right["text"])
        self.assertEqual(right["material"], plan["material"])
        self.assertEqual(right["toolSpec"]["name"], READER)
        run = self.report(self.start(plan))
        key = run["id"]
        path = self.db.evaluations.reports.inputs_path(key)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("private-identity", path.read_text())
        self.assertNotIn(TRIAL_CASE["rubric"], path.read_text())
        self.assertNotIn(plan["token"], path.read_text())
        self.body.write_text("edited later")
        fresh = Catalog(self.home, self.db.data, read_only=True)
        original = fresh.request("eval-inputs", {"id": key})
        self.assertEqual(original["source"], "saved")
        self.assertEqual(original["common"], plan["common"])
        for row, preview in zip(original["inputs"], plan["inputs"]):
            self.assertEqual({k: row[k] for k in preview}, preview)
            self.assertFalse(row["loaded"])
            self.assertTrue(row["submitted"])
        self.request("remove", id=key, confirm=True)
        self.assertFalse(path.exists())

    def test_tampered_input_fails_closed_but_report_remains_readable(self):
        report = self.failed_batch()
        store = self.db.evaluations.reports
        key = report["id"]
        preview = self.request("resume-preview", id=key)
        path = store.inputs_path(key)
        original = path.read_bytes()
        path.write_bytes(original.replace(b"APPROVED_BODY", b"OTHER_BODY"))
        receipt = self.request("inputs", id=key)
        self.assertEqual((receipt["source"], receipt["inputs"]), ("unavailable", []))
        with self.assertRaises(ValueError):
            self.start(preview)
        with self.assertRaises(ValueError):
            self.request("resume-preview", id=key)
        self.assertEqual(self.request("report", id=key), report)
        path.write_bytes(original)
        report.pop("inputDigest")
        store.save(report)
        self.assertEqual(self.request("inputs", id=key)["source"], "unavailable")
        with self.assertRaises(ValueError):
            self.request("resume-preview", id=key)
        self.assertEqual(len(self.calls), 2)

    def test_legacy_ordinary_report_reconstructs_only_while_digest_matches(self):
        report = self.report(self.start(self.plan()))
        key = report["id"]
        store = self.db.evaluations.reports
        report.pop("fingerprints")
        report.pop("inputDigest")
        store.inputs_path(key).unlink()
        store.save(report)
        before = store.path_for(key).read_bytes()
        history = self.request("inputs", id=key)
        self.assertEqual(history["source"], "reconstructed")
        self.assertEqual(history["inputs"][1]["text"], self.calls[1][1][0]["text"])
        self.body.write_text(self.body.read_text() + "changed")
        self.db.refresh()
        self.assertEqual(self.request("inputs", id=key)["source"], "unavailable")
        self.assertEqual(before, store.path_for(key).read_bytes())
        self.assertFalse(store.inputs_path(key).exists())

    def test_optional_demo_preview_and_attachment_byte_drift(self):
        demo = create_demo(self.root / "demo")
        item = next(i for i in demo.snapshot()["items"] if i["name"] == "product-prd")
        sample = demo.request("eval-preview", {**self.payload, "mode": "optional", "skillId": item["id"]})
        self.assertEqual(len(sample["inputs"]), 2)
        self.assertIsNone(sample["inputs"][0]["toolSpec"])
        self.assertEqual(sample["inputs"][1]["toolSpec"]["name"], READER)
        self.assertNotIn("token", sample)
        path = self.skill / "references/test.md"
        path.parent.mkdir()
        path.write_text("password=abcdefg")
        self.payload["files"] = ["references/test.md"]
        plan = self.plan()
        path.write_text("password=abcdefh")
        with self.assertRaisesRegex(ValueError, "变化"):
            self.start(plan)
        self.assertEqual(self.calls, [])

    def test_previous_is_looked_up_for_current_question(self):
        first = self.report(self.start(self.plan()))
        other = {"prompt": "distinct second question"}
        self.payload["cases"] = [other]
        second = self.report(self.start(self.plan()))
        self.payload["cases"] = [TRIAL_CASE, other]
        now = self.report(self.start(self.plan()))
        self.assertEqual(self.request("previous", id=now["id"], index=0)["id"], first["id"])
        self.assertEqual(self.request("previous", id=now["id"], index=1)["id"], second["id"])
        for invalid in (-1, True, "0", 2):
            with self.assertRaises(ValueError):
                self.request("previous", id=now["id"], index=invalid)

    def test_previous_skips_damaged_or_inconsistent_evidence(self):
        first, second, current = [self.report(self.start(self.plan())) for _ in range(3)]
        store = self.db.evaluations.reports
        for mutate in (lambda r: r.pop("files"), lambda r: r.update(provider="other"),
                       lambda r: r["cases"][0]["withSkill"].update(verified=False)):
            altered = deepcopy(second)
            mutate(altered)
            store.save(altered)
            self.assertEqual(self.request("previous", id=current["id"])["id"], first["id"])
        store.save(second)
        store.inputs_path(second["id"]).write_text("{}")
        self.assertEqual(self.request("previous", id=current["id"])["id"], first["id"])
        store.inputs_path(current["id"]).write_text("{}")
        self.assertFalse(self.request("previous", id=current["id"]))


class TestProtocol(unittest.TestCase):
    def test_custom_provider_credits_and_proxy(self):
        for config in ({"model_provider": "cc-switch"}, {"chatgpt_base_url": "https://example.net"},
                       {"openai_base_url": "https://example.net"}, {"model_providers": {"openai": {}}}):
            with self.assertRaises(Failure):
                _official(config)
        for reply in ({}, {"rateLimits": {"primary": {"usedPercent": 100}}},
                      {"ordinaryUsageAllowed": False}, {"rateLimits": {"spendControlReached": True}}):
            with self.assertRaises(Failure):
                _limits(reply)

    def test_thread_requires_explicit_isolation_confirmation(self):
        safe = {"model": "test", "modelProvider": "openai", "isolatedDynamicTools": True,
                "instructionSources": [], "approvalPolicy": "never", "sandbox": {"type": "readOnly", "networkAccess": False},
                "thread": {"modelProvider": "openai", "id": "T", "ephemeral": True, "environments": []}}
        plan = {"model": "test", "effort": "low"}
        self.assertTrue(Codex.validate_thread(safe, plan))
        for values in ({"isolatedDynamicTools": False}, {"instructionSources": ["AGENTS.md"]},
                       {"model": "other"}, {"sandbox": {"type": "readOnly", "networkAccess": True}},
                       {"approvalPolicy": "on-request"}, {"thread": {**safe["thread"], "ephemeral": False}}):
            with self.assertRaises(Failure):
                Codex.validate_thread({**safe, **values}, plan)


class Replay(Codex):
    """Deterministic App Server events. Never starts a process."""
    def __init__(self, sequence):
        super().__init__(None)
        self.version = "fixture"
        self.events = iter(sequence)
        self.sent = []

    def account(self):
        return "example"

    def start_thread(self, plan, optional):
        return {"id": "T"}

    def send(self, packet, interrupt=False):
        self.sent.append(packet)

    def receive(self, deadline):
        return next(self.events)


def event(method, **params):
    return {"method": method, "params": {"threadId": "T", "turnId": "A", **params}}


class TestTurn(unittest.TestCase):
    def run_sequence(self, messages, error="", optional=False):
        started = {"id": 1, "result": {"turn": {"id": "A"}}}
        plan = {"account": "example", "model": "fixture", "effort": "low", "material": "APPROVED_TEXT",
                "mode": "optional" if optional else "attached"}
        self.client = Replay([started, *messages])
        self.out = {}
        args = (plan, {"prompt": "question"}, optional, self.out)
        if error:
            with self.assertRaisesRegex(Failure, error):
                self.client.run_turn(*args)
        else:
            self.client.run_turn(*args)

    def timed_sequence(self, events, expected="", batch=None):
        # The fake pipe blocks until the scheduled packet or deadline, whichever comes first.
        clock = [0]
        packets = iter([(0, {"id": 1, "result": {"turn": {"id": "A"}}}), *events])
        client = Replay([])
        client.batch_deadline = batch
        def receive(deadline):
            when, packet = next(packets)
            clock[0] = min(when, deadline)
            client.check(deadline)
            return packet
        client.receive = receive
        output, progress = {}, []
        client.on_submitted = lambda: progress.append(output["submitted"])
        client.on_progress = lambda n: progress.append(n)
        plan = {"mode": "attached", "model": "fixture", "account": "example", "effort": "low"}
        with patch("skilldesk.codex_eval.time.monotonic", side_effect=lambda: clock[0]):
            if expected:
                with self.assertRaisesRegex(Failure, expected):
                    client.run_turn(plan, {"prompt": "q"}, False, output)
                self.assertEqual(client.sent[-1]["method"], "turn/interrupt")
            else:
                client.run_turn(plan, {"prompt": "q"}, False, output)
                self.assertEqual(len(client.sent), 1)
        self.assertEqual(sum(msg["method"] == "turn/start" for msg in client.sent), 1)
        return output, progress, clock[0]

    def test_long_answer_continues_past_150_seconds_with_matching_text(self):
        echo = {"type": "userMessage", "content": [{"type": "text", "text": "q"}]}
        final = {"type": "agentMessage", "text": "1" * 22041 + "完", "id": "x", "phase": "final_answer"}
        output, progress, elapsed = self.timed_sequence([
            (1, event("item/completed", item=echo)),
            (100, event("item/agentMessage/delta", itemId="x", delta="1" * 22041)),
            (200, event("item/agentMessage/delta", itemId="x", delta="完")),
            (210, event("item/completed", item=final)),
            (211, event("turn/completed", turn={"id": "A", "status": "completed"}))])
        self.assertEqual(output["answer"], final["text"])
        self.assertEqual(progress, [True, 22041, 22042])
        self.assertEqual(elapsed, 211)

    def test_keepalives_empty_deltas_or_unrelated_events_do_not_extend_wait(self):
        delta = "item/agentMessage/delta"
        output, _, elapsed = self.timed_sequence([
            (20, event(delta, itemId="x", delta="first")),
            (90, event(delta, itemId="x", delta="other", threadId="Z")),
            (100, event(delta, itemId="x", delta="other", turnId="Z")),
            (110, event("thread/tokenUsage/updated", tokenUsage={"total": {"totalTokens": 22}})),
            (120, event(delta, itemId="x", delta="")),
            (135, event(delta, itemId="x", delta="  ")),
            (180, event("heartbeat"))], "150 秒")
        self.assertEqual(elapsed, 170)
        self.assertEqual(output["partial"].strip(), "first")
        self.assertEqual(output["usage"]["totalTokens"], 22)

    def test_long_stream_cannot_exceed_turn_or_batch_limits(self):
        messages = [(t, event("item/agentMessage/delta", itemId="x", delta="x")) for t in range(100, 601, 100)]
        for limit, message, expected in ((900, "8 分钟", 480), (205, "15 分钟", 205)):
            output, _, elapsed = self.timed_sequence(messages, message, limit)
            self.assertEqual(elapsed, expected)
            self.assertEqual(output["partial"], "x" * (expected // 100))

    def test_unapproved_tool_or_wrong_thread_is_never_given_material(self):
        req = dict(callId="tool-id", tool=READER, arguments={})
        for override in ({"threadId": "other"}, {"turnId": "other"}, {"tool": "run"},
                         {"namespace": "foreign"}, {"arguments": {"path": "/outside"}}, {"callId": ""}):
            self.run_sequence([{**event("item/tool/call", **{**req, **override}), "id": 21}], "未授权", True)
            self.assertNotIn("APPROVED_TEXT", json.dumps(self.client.sent))
            self.assertIn("error", self.client.sent[-2])
            self.assertEqual(self.client.sent[-1]["method"], "turn/interrupt")

    def test_duplicate_reads_or_inconsistent_tool_receipt_stop(self):
        request = {**event("item/tool/call", tool=READER, callId="read", arguments={}), "id": 21}
        tool = dict(type="dynamicToolCall", id="read", tool=READER, arguments={}, success=True,
                    status="completed", contentItems=[{"type": "inputText", "text": "differs"}])
        self.run_sequence([request, event("item/completed", item=tool)], "读取回执", True)
        self.assertFalse(self.out["loaded"])
        self.run_sequence([request, request], "未授权", True)
        self.assertEqual(json.dumps(self.client.sent).count("APPROVED_TEXT"), 1)

    def test_echo_and_partial_answer_survive_failure(self):
        bad = {"type": "userMessage", "content": [{"type": "text", "text": "different"}]}
        self.run_sequence([event("item/completed", item=bad)], "输入")
        self.assertFalse(self.out["verified"])
        partial = event("item/agentMessage/delta", itemId="x", delta="first text")
        self.run_sequence([partial, event("error", error={"message": "usage_limit", "willRetry": True})], "额度")
        self.assertEqual(self.out["partial"], "first text")
        self.assertEqual(self.client.sent[-1]["method"], "turn/interrupt")

    def test_model_change_and_account_change(self):
        self.run_sequence([event("model/rerouted", fromModel="fixture", toModel="other")], "模型")
        self.assertTrue(self.out["rerouted"])
        self.run_sequence([event("account/updated", authMode="apikey")], "ChatGPT")

    def test_cannot_replace_original_or_use_missing_evidence(self):
        answer = {"type": "agentMessage", "text": "original", "id": "1", "phase": "final_answer"}
        first = event("item/completed", item=answer)
        self.run_sequence([first, event("item/completed", item={**answer, "text": "another"})], "首份")
        self.assertEqual(self.out["answer"], "original")
        self.run_sequence([first, event("turn/completed", turn={"id": "A", "status": "completed"})], "缺少")
        self.assertFalse(self.out["verified"])

    def test_thread_cannot_be_reused_and_batch_is_bounded(self):
        client = Replay([])
        client.threads.add("T")
        with self.assertRaisesRegex(Failure, "重复"):
            client.run_turn({"mode": "optional", "account": "example"}, {}, False, {})
        self.assertEqual(client.sent, [])
        client.batch_deadline = time.monotonic() - 1
        with self.assertRaisesRegex(Failure, "15 分钟"):
            client.check(time.monotonic() + 100)
