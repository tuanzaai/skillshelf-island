"""Offline upgrade tests. Only temporary personal files and replayed model responses."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from skilldesk.catalog import Catalog
from skilldesk.demo import create_demo
from tests import test_evaluation as fixtures
from tests.material_fixture import PRD_PROMPTS, PRD_RULES


def ref(obj):
    return {k: obj[k] for k in ("id", "revision")}


class Maintenance(unittest.TestCase):
    request = fixtures.TestEvaluation.request
    close = fixtures.TestEvaluation.close
    start = fixtures.TestEvaluation.start
    report = fixtures.TestEvaluation.report
    plan = fixtures.TestEvaluation.plan

    def setUp(self):
        fixtures.TestEvaluation.setUp(self)
        self.body.write_text(self.body.read_text() + "\n".join(PRD_RULES.values()) + "\n")
        self.refs = ["references/prd-template.md", "references/self-check.md", "references/product.md"]
        (self.skill / "references").mkdir()
        for item, marker in zip(self.refs, ("TEMPLATE", "CHECKLIST", "PRODUCT")):
            (self.skill / item).write_text(marker)
        self.cases = [
            {"name": "review-no-write", "prompt": PRD_PROMPTS["review-no-write"], "rubric": "PRIVATE_NOTES"},
            {"name": "skip-question", "prompt": PRD_PROMPTS["skip-question"], "terms": "待确认"},
            {"name": "traditional-prd-only", "prompt": PRD_PROMPTS["traditional-prd-only"]}]
        for case in self.cases:
            folder = self.skill / "evals" / case["name"]
            folder.mkdir(parents=True)
            (folder / "prompt.md").write_text(case["prompt"])
        self.payload.update(files=self.refs, cases=self.cases)
        self.original = self.body.read_bytes()
        self.db.refresh()

    def copy(self, action, **data):
        return self.request("copy-" + action, **data)

    def create(self, **params):
        info = self.copy("advice", skillId=self.key)
        return self.copy("create", **{"skillId": self.key, "hash": info["skill"]["hash"],
                                     "cases": self.cases, "files": self.refs, **params})

    def edit(self, obj, **params):
        defaults = dict(body=obj["body"] + "修订内容\n", choices=[c["keep"] for c in obj["cases"]])
        return self.copy("save", **ref(obj), **{**defaults, **params})

    def pair(self, obj, indexes=None):
        self.request("connect")
        return self.request("pair-preview", **ref(obj), model="sample", indexes=[1] if indexes is None else indexes)

    def confirm(self, preview):
        return self.copy("file-confirm", token=preview["token"], confirm=True)

    def apply_preview(self, obj):
        run = self.report(self.start(self.pair(obj)))
        return self.copy("file-preview", **ref(obj), operation="apply", reportId=run["id"])

    def test_recommendations_preserve_approved_report_and_compare_real_inputs(self):
        old = self.report(self.start(self.plan()))
        before = self.db.evaluations.reports.path_for(old["id"]).read_bytes()
        self.calls.clear()
        advice = self.copy("advice", skillId=self.key)
        self.assertEqual(advice["origin"], old["id"])
        self.assertFalse(self.calls)
        obj = self.create(origin=old["id"], cases=[{"prompt":"injection"}], files=[])
        self.assertEqual([c["keep"] for c in obj["cases"]], [self.refs[2:], [], self.refs[2:]])
        self.assertEqual([c["changed"] for c in obj["entries"]], [True, True, True])
        self.assertEqual(obj["original"], obj["body"])
        self.assertEqual(Path(obj["location"]).stat().st_mode & 0o777, 0o600)
        for bad in ([], [-1], ["1"], [False], [0, 0], [3], None):
            with self.assertRaises(ValueError):
                self.request("connect")
                self.request("pair-preview", **ref(obj), indexes=bad, model="sample")
        plan = self.pair(obj)
        self.assertEqual(plan["tasks"], 2)
        self.assertEqual(plan["cases"][0]["prompt"], self.cases[1]["prompt"])
        self.assertEqual(plan["alternatives"], [self.original.decode()])
        self.assertFalse(self.calls)
        result = self.report(self.start(plan))
        self.assertEqual(result["state"], "completed", result.get("error"))
        self.assertEqual(len(self.calls), 2)
        for idx, (provided, turns) in enumerate(self.calls):
            self.assertTrue(provided)
            value = turns[0]["text"]
            self.assertIn("APPROVED_BODY", value)
            self.assertTrue(value.endswith(self.cases[1]["prompt"]))
            self.assertEqual("TEMPLATE" in value, not idx)
            self.assertEqual("CHECKLIST" in value, not idx)
            self.assertNotIn("PRIVATE_NOTES", value)
        self.assertTrue(result["cases"][0]["comparable"])
        self.assertEqual(result["pair"]["revision"], obj["revision"])
        self.assertNotIn("APPROVED_BODY", json.dumps(result))
        self.assertFalse(self.request("previous", id=result["id"]))
        self.assertEqual(before, self.db.evaluations.reports.path_for(old["id"]).read_bytes())
        self.assertEqual(self.request("status")["latest"]["kind"], "pair")
        self.assertEqual(self.copy("open", id=obj["id"])["runs"][0]["id"], result["id"])
        with self.assertRaisesRegex(ValueError, "无需替换"):
            self.copy("file-preview", **ref(obj), operation="apply", reportId=result["id"])
        self.copy("pin", **ref(obj), pinned=True, reportId=result["id"])
        self.assertTrue(self.copy("list")["copies"][0]["pinned"])
        self.assertEqual(self.body.read_bytes(), self.original)

    def test_edit_creates_new_version_and_stales_testing_and_install_previews(self):
        obj = self.edit(self.create())
        first = self.apply_preview(obj)
        plan = self.pair(obj)
        updated = self.edit(obj, body=obj["body"] + "changed")
        self.assertEqual(updated["version"], 3)
        for op in (lambda: self.start(plan), lambda: self.confirm(first), lambda: self.edit(obj)):
            with self.assertRaisesRegex(ValueError, "副本已变化"):
                op()
        with self.assertRaisesRegex(ValueError, "完成这版"):
            self.copy("file-preview", **ref(updated), operation="apply", reportId=updated["runs"][0]["id"])
        self.assertEqual(self.body.read_bytes(), self.original)
        self.assertEqual(len(self.calls), 2)

    def test_archived_version_shows_exact_tested_body_and_case_coverage(self):
        obj = self.edit(self.create())
        report = self.report(self.start(self.pair(obj)))
        self.request("review", id=report["id"], index=0, review="same")
        updated = self.edit(obj, body=obj["body"]+"下一稿", choices=[[], self.refs, []])
        self.assertFalse(any(c.get("tested") for c in updated["entries"]))
        old = self.copy("open", **ref(obj))
        self.assertEqual(old["status"], "historical")
        self.assertEqual(old["body"], obj["body"])
        self.assertEqual(old["revision"], obj["revision"])
        self.assertEqual(old["cases"], obj["cases"])
        self.assertEqual([i for i,c in enumerate(old["entries"]) if c.get("tested")], [1])
        self.assertEqual(old["entries"][1]["tested"]["review"], "same")
        self.assertEqual(old["entries"][1]["tested"]["totals"], [22,22])
        with self.assertRaises(ValueError):
            self.copy("file-preview", **ref(old), operation="apply", reportId=report["id"])
        with self.assertRaises(ValueError):
            self.edit(old)

    def test_a_renamed_or_edited_task_does_not_inherit_preset_routing(self):
        obj = self.create(cases=[{"name":"skip-question","prompt":"write a full document"}])
        self.assertEqual(obj["cases"][0]["keep"], self.refs)
        self.assertFalse(obj["entries"][0]["changed"])
        with self.assertRaisesRegex(ValueError, "材料不同"):
            self.pair(obj, [0])

    def test_apply_and_restore_after_restart_are_exact_and_exclusive(self):
        original = b"\xef\xbb\xbf" + self.original.replace(b"\n", b"\r\n")
        self.body.write_bytes(original)
        self.body.chmod(0o640)
        self.db.refresh()
        obj = self.edit(self.create())
        info = self.apply_preview(obj)
        self.assertEqual(self.body.read_bytes(), original)
        self.assertIn("+修订内容", info["diff"])
        self.assertFalse(Path(info["backup"]).exists())
        for params in ({"confirm": False}, {"confirm": 1}, {"confirm": True, "path": "/other"}):
            with self.assertRaises(ValueError):
                self.copy("file-confirm", token=info["token"], **params)
            info = self.copy("file-preview", **ref(obj), operation="apply",
                             reportId=self.request("status")["latest"]["id"])
        installed = self.confirm(info)
        self.assertEqual(installed["status"], "applied")
        self.assertIn("修订内容".encode(), self.body.read_bytes())
        self.assertEqual(self.body.stat().st_mode & 0o777, 0o640)
        self.assertEqual(Path(info["backup"]).stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            self.confirm(info)
        with self.assertRaises(ValueError):
            self.copy("remove", **ref(installed), confirm=True)
        self.close()
        self.db = Catalog(self.home, self.db.data)
        undo = self.copy("file-preview", **ref(installed), operation="restore")
        self.assertIn("-修订内容", undo["diff"])
        self.assertEqual(self.confirm(undo)["status"], "restored")
        self.assertEqual(self.body.read_bytes(), original)
        self.assertEqual(self.body.stat().st_mode & 0o777, 0o640)
        self.assertEqual((self.skill / self.refs[0]).read_text(), "TEMPLATE")
        self.assertFalse((self.home/".codex/config.toml").exists())
        self.assertFalse((self.home/".gemini/settings.json").exists())

    def test_restore_refuses_external_edit_and_tampered_backup(self):
        obj = self.edit(self.create())
        info = self.apply_preview(obj)
        self.confirm(info)
        undo = self.copy("file-preview", **ref(obj), operation="restore")
        active = self.body.read_bytes()
        self.body.write_text("user change")
        with self.assertRaises(ValueError):
            self.confirm(undo)
        self.assertEqual(self.body.read_text(), "user change")
        self.body.write_bytes(active)
        backup = Path(info["backup"])
        saved = json.loads(backup.read_bytes())
        backup.write_text(json.dumps({**saved, "bytes": "YWJj"}))
        with self.assertRaises(ValueError):
            self.copy("file-preview", **ref(obj), operation="restore")
        self.assertEqual(self.body.read_bytes(), active)

    def test_cancel_and_expired_preview_do_not_write_or_create_backup(self):
        obj = self.edit(self.create())
        first = self.apply_preview(obj)
        self.assertTrue(any("共同" in w or "同时影响" in w for w in first["warnings"]))
        self.assertTrue(any("1 / 3" in w for w in first["warnings"]))
        self.assertTrue(any("附件和正文" in w for w in first["warnings"]))
        self.copy("file-cancel", token=first["token"])
        with self.assertRaisesRegex(ValueError, "失效"):
            self.confirm(first)
        second = self.apply_preview(obj)
        with patch("skilldesk.upgrade_files.time.monotonic", return_value=10**15):
            with self.assertRaisesRegex(ValueError, "失效"):
                self.confirm(second)
        self.assertEqual(self.body.read_bytes(), self.original)
        self.assertFalse(Path(first["backup"]).exists())

    def test_reopen_after_interrupted_commit_preserves_recovery_and_original_bytes(self):
        obj = self.edit(self.create())
        first = self.apply_preview(obj)
        copies = self.db.evaluations.copies
        save = copies.save
        def break_final(item):
            if item["status"] == "applied":
                raise OSError("temporary storage unavailable")
            return save(item)
        with patch.object(copies, "save", side_effect=break_final):
            with self.assertRaises(OSError):
                self.confirm(first)
        self.close()
        self.db = Catalog(self.home, self.db.data)
        self.assertEqual(self.copy("open", id=obj["id"])["status"], "applied")
        restored = self.confirm(self.copy("file-preview", **ref(obj), operation="restore"))
        self.assertEqual(restored["status"], "restored")
        self.assertEqual(self.body.read_bytes(), self.original)
        self.body.write_text("new independently edited skill")
        self.assertEqual(self.copy("open", id=obj["id"])["status"], "restored")

    def test_unreviewed_copy_without_completed_evidence_cannot_install(self):
        obj = self.edit(self.create())
        self.behavior = "fail"
        result = self.report(self.start(self.pair(obj)))
        self.assertEqual(result["state"], "failed")
        with self.assertRaisesRegex(ValueError, "完成这版"):
            self.copy("file-preview", **ref(obj), operation="apply", reportId=result["id"])
        self.behavior = ""
        ordinary = self.report(self.start(self.plan()))
        with self.assertRaisesRegex(ValueError, "完成这版"):
            self.copy("file-preview", **ref(obj), operation="apply", reportId=ordinary["id"])
        self.assertEqual(self.body.read_bytes(), self.original)

    def test_stale_material_blocks_test_and_replacement(self):
        obj = self.edit(self.create())
        info = self.apply_preview(obj)
        plan = self.pair(obj)
        (self.skill / self.refs[0]).write_text("changed")
        self.assertTrue(self.copy("open", id=obj["id"])["problem"])
        with self.assertRaises(ValueError):
            self.start(plan)
        with self.assertRaises(ValueError):
            self.confirm(info)
        self.assertEqual(self.body.read_bytes(), self.original)
        self.assertEqual(len(self.calls), 2)

    def test_bad_header_secrets_or_unauthorized_files_are_rejected(self):
        obj = self.create()
        for body in ("", "---\nname: x\n---\nbody", obj["body"].replace("product-prd", "evil"),
                     obj["body"]+"password=12345678", "\0", "a"*32001):
            with self.assertRaises(ValueError):
                self.edit(obj, body=body)
        for bad in ([], [[], [], ["../outside"]], ["bad", [], []], [None, [], []]):
            with self.assertRaises(ValueError):
                self.edit(obj, choices=bad)
        with self.assertRaises(ValueError):
            self.copy("open", id="../x")
        with self.assertRaises(ValueError):
            self.copy("remove", **ref(obj), confirm=1)
        self.assertEqual(self.copy("list")["copies"][0]["version"], 1)

    def test_symlink_or_hardlink_swap_blocks_install(self):
        for link in ("hard", "soft"):
            obj = self.edit(self.create())
            preview = self.apply_preview(obj)
            other = self.skill / "other.md"
            self.body.rename(other)
            os.link(other, self.body) if link == "hard" else self.body.symlink_to(other)
            with self.assertRaises(ValueError):
                self.confirm(preview)
            self.assertEqual(other.read_bytes(), self.original)
            self.body.unlink()
            other.rename(self.body)

    def test_readonly_and_demo_guard(self):
        demo = create_demo(self.root / "demo")
        key = next(i for i in demo.snapshot()["items"] if i["name"] == "product-prd")
        obj = demo.request("eval-copy-create", {"skillId":key["id"], "hash":key["hash"],
                                               "cases":[{"prompt":"demo"}]})
        self.assertEqual(obj["status"], "draft")
        proposal = demo.request("eval-proposal-preview", {**ref(obj), "goal": "fix"})
        self.assertNotIn("token", proposal)
        with self.assertRaises(ValueError):
            demo.request("eval-copy-file-preview", {**ref(obj), "operation":"apply"})
        with self.assertRaises(ValueError):
            demo.request("eval-start", {"confirm": True})
        ro = Catalog(self.home, self.db.data, read_only=True)
        for cmd in ("create", "save", "remove", "file-preview", "file-confirm", "pin"):
            with self.assertRaises(ValueError):
                ro.request("eval-copy-"+cmd, {})
        self.assertFalse(self.calls)

    def test_generation_is_one_separate_task_and_never_applies_or_includes_original_attachments(self):
        obj = self.edit(self.create())
        self.request("connect")
        plan = self.request("proposal-preview", **ref(obj), model="sample", goal="精简重复说明")
        self.assertEqual(plan["tasks"], 1)
        self.assertEqual(plan["files"], [])
        self.assertEqual(plan["material"], obj["body"])
        self.assertFalse(self.calls)
        result = self.report(self.start(plan))
        self.assertEqual(result["state"], "completed")
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.calls[0][0])
        sent = self.calls[0][1][0]["text"]
        self.assertNotIn("CHECKLIST", sent)
        self.assertNotIn("PRIVATE_NOTES", sent)
        self.assertIn("精简重复说明", sent)
        self.assertEqual(self.request("status")["latest"]["tasks"], 1)
        self.assertEqual(self.copy("open", id=obj["id"])["revision"], obj["revision"])
        self.assertEqual(self.body.read_bytes(), self.original)
        with self.assertRaises(ValueError):
            self.copy("file-preview", **ref(obj), reportId=result["id"], operation="apply")

    def test_resume_only_unstarted_pair_sides_and_keep_first_attempt(self):
        obj = self.create()
        plan = self.pair(obj, [0, 1])
        self.behavior = "fail"
        failed = self.report(self.start(plan))
        self.assertEqual(len(self.calls), 1)
        self.behavior = ""
        resume = self.request("resume-preview", id=failed["id"])
        self.assertEqual(resume["jobs"], [(0,"withSkill"),(1,"withSkill"),(1,"baseline")])
        result = self.report(self.start(resume))
        self.assertEqual(result["state"], "partial")
        self.assertEqual(result["cases"][0]["baseline"], failed["cases"][0]["baseline"])
        self.assertEqual(len(self.calls), 4)
        self.assertTrue(all(x[0] for x in self.calls))
        self.assertIn("PRODUCT", self.calls[1][1][0]["text"])
        self.assertNotIn("CHECKLIST",self.calls[1][1][0]["text"])
        self.assertNotIn("TEMPLATE",self.calls[1][1][0]["text"])
        self.assertNotIn("CHECKLIST",self.calls[2][1][0]["text"])
        self.assertIn("TEMPLATE",self.calls[3][1][0]["text"])

    def test_extra_is_opt_in_per_case_and_original_and_saved_packets_stay_fixed(self):
        prod = self.refs[-1]
        obj = self.create(files=self.refs[:2])
        advice = obj["entries"][0]["advice"]
        self.assertEqual((advice["extra"], advice["missing"], obj["cases"][0]["keep"]), ([prod], [], []))
        args = {"body": obj["body"], "choices": [[prod], [], []]}
        snapshot = Path(obj["location"]).read_bytes()
        for fingerprints in ({}, {prod: "wrong"}, [], None):
            with self.assertRaises(ValueError):
                self.edit(obj, **args, fingerprints=fingerprints)
        self.assertEqual(Path(obj["location"]).read_bytes(), snapshot)
        current = self.edit(obj, **args, fingerprints={prod: obj["referenceInfo"][prod]["digest"]})
        for field in ("original", "files", "baseDigest", "size"):
            self.assertEqual(obj[field], current[field])
        self.assertEqual([c["keep"] for c in current["cases"]], [[prod], [], []])
        preview = self.pair(current, [2, 0])
        self.assertEqual([job["files"] for job in preview["inputs"]], [self.refs[:2], [], [prod], self.refs[:2]])
        self.assertNotIn("PRODUCT", preview["material"])
        self.assertIn("PRODUCT", preview["alternatives"][1])
        report = self.report(self.start(preview))
        self.assertEqual([turns[0]["text"] for _, turns in self.calls], [r["text"] for r in preview["inputs"]])
        changed = self.edit(current, body=current["body"], choices=[[], [], []])
        self.assertNotIn("PRODUCT", json.dumps(self.db.evaluations.copies.read(changed["id"])["extraParts"]))
        self.assertFalse(any(c.get("tested") for c in changed["entries"]))
        (self.skill / prod).write_text("NEW FILE")
        archive = self.copy("open", **ref(current))
        self.assertEqual(archive["status"], "historical")
        self.assertEqual(archive["entries"][0]["tested"]["id"], report["id"])
        self.assertEqual(archive["sizes"][prod], current["sizes"][prod])
        self.copy("remove", **ref(changed), confirm=True)
        history = self.request("inputs", id=report["id"])
        self.assertEqual(history["source"], "saved")
        self.assertEqual(history["inputs"][2]["text"], preview["inputs"][2]["text"])
        self.assertEqual(self.request("report", id=report["id"]), report)

    def test_missing_replaced_or_linked_extra_never_enters_a_plan(self):
        prod = self.refs[-1]
        path = self.skill / prod
        path.unlink()
        obj = self.create(files=self.refs[:2])
        self.assertEqual(obj["entries"][0]["advice"]["missing"], [prod])
        self.assertNotIn(prod, obj["references"])
        path.write_text("secret=abcdefghi")
        current = self.copy("open", **ref(obj))
        self.assertEqual(current["revision"], obj["revision"])
        args = dict(body=obj["body"], choices=[[prod], [], []],
                    fingerprints={prod: current["referenceInfo"][prod]["digest"]})
        path.write_text("secret=abcdefghj")
        with self.assertRaises(ValueError):
            self.edit(obj, **args)
        path.write_text("secret=abcdefghi")
        updated = self.edit(obj, **args)
        plan = self.pair(updated, [0])
        self.assertTrue(plan["masked"])
        self.assertNotIn("abcdefghi", json.dumps(plan))
        path.write_text("secret=abcdefghj")
        with self.assertRaises(ValueError):
            self.start(plan)
        stale = self.copy("open", **ref(updated))
        self.assertEqual(stale["staleExtras"], [prod])
        with self.assertRaises(ValueError):
            self.edit(stale, **{**args, "fingerprints": {prod: stale["referenceInfo"][prod]["digest"]}})
        path.unlink()
        path.symlink_to(self.body)
        with self.assertRaises(ValueError):
            self.pair(updated, [0])
        with self.assertRaises(ValueError):
            self.edit(updated, **args)
        repaired = self.edit(stale, body=stale["body"], choices=[[], [], []])
        self.assertFalse(repaired["problem"])
        self.assertEqual(repaired["entries"][0]["advice"]["missing"], [prod])
        self.assertEqual(self.calls, [])

    def test_limits_apply_per_task_and_rejected_edits_leave_revision_intact(self):
        names = [f"references/add-{i}.md" for i in range(6)]
        for name in names:
            (self.skill / name).write_text("x" * 5700)
        obj = self.create(files=[])
        fingerprints = {f: obj["referenceInfo"][f]["digest"] for f in names}
        for bad in (names, names[:1]*2, ["references/../SKILL.md"], ["/etc/passwd"], ["references/not-listed"]):
            with self.assertRaises(ValueError):
                self.edit(obj, choices=[bad, [], []], fingerprints=fingerprints)
        with self.assertRaisesRegex(ValueError, "32,000"):
            self.edit(obj, choices=[names[:5], [], []], body=obj["body"] + "x"*3400, fingerprints=fingerprints)
        valid = self.edit(obj, choices=[names[:5], names[5:], []], fingerprints=fingerprints)
        self.assertEqual(valid["version"], 2)
        self.assertEqual([len(c["keep"]) for c in valid["cases"]], [5, 1, 0])
        self.assertEqual(self.pair(valid, [0, 1])["tasks"], 4)

    def test_evidence_binds_original_prompt_files_version_and_receipts(self):
        obj = self.edit(self.create())
        run = self.report(self.start(self.pair(obj)))
        store = self.db.evaluations.reports
        for mutate in (
                lambda r: r["cases"][0].update(prompt="changed"),
                lambda r: r["pair"]["variants"][0].update(index=0),
                lambda r: r["pair"]["variants"][0].update(files=self.refs),
                lambda r: r["pair"]["variants"][0].update(digest="another"),
                lambda r: r["pair"].update(version=1),
                lambda r: r["cases"][0]["baseline"].update(answer="  "),
                lambda r: r["cases"][0]["withSkill"].update(verified=False),
                lambda r: r["cases"][0]["withSkill"].update(thread=r["cases"][0]["baseline"]["thread"]),
                lambda r: r.pop("inputDigest")):
            record = json.loads(json.dumps(run))
            mutate(record)
            store.save(record)
            view = self.copy("open", **ref(obj))
            self.assertFalse(any(entry.get("tested") for entry in view["entries"]))
            with self.assertRaises(ValueError):
                self.copy("pin", **ref(obj), pinned=True, reportId=run["id"])
            with self.assertRaises(ValueError):
                self.copy("file-preview", **ref(obj), operation="apply", reportId=run["id"])
        self.assertEqual(self.body.read_bytes(), self.original)

    def test_extra_resume_preserves_packet_and_never_retries_attempted_side(self):
        prod = self.refs[-1]
        obj = self.create(files=self.refs[:2])
        obj = self.edit(obj, choices=[[prod], [], []], fingerprints={prod: obj["referenceInfo"][prod]["digest"]})
        first = self.pair(obj, [0, 1])
        self.behavior = "fail"
        report = self.report(self.start(first))
        path = self.db.evaluations.reports.inputs_path(report["id"])
        saved = path.read_bytes()
        self.behavior = ""
        resume = self.request("resume-preview", id=report["id"])
        self.assertEqual(resume["inputs"], first["inputs"][1:])
        (self.skill / prod).write_text("REPLACED")
        with self.assertRaises(ValueError):
            self.start(resume)
        with self.assertRaises(ValueError):
            self.request("resume-preview", id=report["id"])
        self.assertEqual(len(self.calls), 1)
        (self.skill / prod).write_text("PRODUCT")
        result = self.report(self.start(self.request("resume-preview", id=report["id"])))
        self.assertEqual(result["cases"][0]["baseline"], report["cases"][0]["baseline"])
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(saved, path.read_bytes())


class AdviceEvidence(unittest.TestCase):
    """Selection eligibility is separate from quality and token evidence."""
    def setUp(self):
        from tempfile import TemporaryDirectory
        from tests.test_lifecycle import fixture, record
        from skilldesk.evaluation import Reports

        tmp = TemporaryDirectory(prefix="shelf-advice-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db, self.key = fixture(self.root)
        self.store = Reports(self.db.data)
        self.run_data = record(self.db, self.key)
        self.key_id = self.run_data["id"]
        for case in self.run_data["cases"]:
            case["baseline"]["usage"]["inputTokens"] = 5
            case["withSkill"]["usage"]["inputTokens"] = 10
        self.store.save(self.run_data)
        guard = patch("skilldesk.evaluation.Codex", side_effect=AssertionError("must remain offline"))
        guard.start()
        self.addCleanup(guard.stop)

    def advice(self, explicit=True):
        args = {"skillId": self.key}
        if explicit:
            args["origin"] = self.key_id
        path = self.store.path_for(self.key_id)
        before = path.read_bytes()
        result = self.db.request("eval-copy-advice", args)
        self.assertEqual(result["origin"], self.key_id)
        self.assertEqual([case["prompt"] for case in result["cases"]], ["test 0", "test 1"])
        self.assertEqual(path.read_bytes(), before)
        return " ".join(result["notes"])

    def assert_no_inference(self, notes):
        for value in ("建议保留", "支持保留", "建议检查不利样本", "更好", "更差", "输入 Token", "130"):
            self.assertNotIn(value, notes)

    def test_trusted_advice_follows_lifecycle_verdict_and_counts_complete_inputs(self):
        notes = self.advice()
        self.assertIn("支持保留", notes)
        self.assertIn("增加 10 个输入 Token", notes)
        self.run_data["cases"][1]["review"] = ""
        self.store.save(self.run_data)
        pending = self.advice()
        self.assertNotIn("支持保留", pending)
        self.assertIn("待人工复核", pending)
        for case in self.run_data["cases"]:
            case["review"] = "worse"
        self.store.save(self.run_data)
        self.assertIn("建议检查不利样本", self.advice())

    def test_missing_snapshot_allows_reusing_prompts_but_never_a_verdict(self):
        self.store.inputs_path(self.key_id).rename(self.root / "removed")
        for explicit in (True, False):
            notes = self.advice(explicit)
            self.assert_no_inference(notes)
            self.assertIn("快照", notes)
        before = self.store.path_for(self.key_id).read_bytes()
        obj = self.db.request("eval-copy-create", {"skillId": self.key, "origin": self.key_id,
                                                  "hash": self.run_data["skill"]["hash"]})
        self.assertEqual([c["prompt"] for c in obj["cases"]], ["test 0", "test 1"])
        self.assertEqual(self.store.path_for(self.key_id).read_bytes(), before)

    def test_incomplete_conflicting_or_unverified_evidence_cannot_support_advice(self):
        report = self.run_data
        side = report["cases"][0]["withSkill"]
        for obj, changes in ((report, {"state": "failed"}), (report, {"tasks": 3}),
                             (side, {"model": "other"}), (side, {"verified": False}),
                             (side, {"loaded": False}), (side, {"answer": ""}),
                             (side, {"submitted": False}), (side, {"thread": "local-1-baseline"})):
            with self.subTest(changes=changes), patch.dict(obj, changes):
                self.store.save(report)
                self.assert_no_inference(self.advice())
                evidence = self.db.request("lifecycle", {})["byId"][self.key]["reports"][0]
                self.assertNotEqual(evidence["status"], "current")
        with patch("skilldesk.lifecycle.MAX_BYTES", 1):
            self.store.save(report)
            self.assert_no_inference(self.advice())

    def test_usage_none_or_invalid_value_is_never_interpreted_as_a_delta(self):
        side = self.run_data["cases"][0]["baseline"]
        for value in (None, [], "bad", {}, {"inputTokens": -120}, {"inputTokens": True},
                      {"inputTokens": 2**53}, {"inputTokens": "0"}, {"inputTokens": 1.5},
                      {"inputTokens": 1, "totalTokens": 0}, {"inputTokens": 0, "outputTokens": -1},
                      {"inputTokens": 1, "cachedInputTokens": 2}, {"totalTokens": 5, "outputTokens": 10},
                      {"inputTokens": 1, "reasoningOutputTokens": -1}, {"inputTokens": 1, "cachedInputTokens": False}):
            with self.subTest(usage=value), patch.dict(side, usage=value):
                self.store.save(self.run_data)
                self.assert_no_inference(self.advice())
        with patch.dict(side, usage={"totalTokens": 12}):
            self.store.save(self.run_data)
            self.assertNotIn("输入 Token", self.advice())
