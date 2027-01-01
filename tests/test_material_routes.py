"""Offline calibration and attachment boundary tests using an isolated home."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from skilldesk.catalog import Catalog
from skilldesk import eval_inputs
from skilldesk.eval_inputs import PRD_CASES, TRIAL, TRIAL_CASE, preview, source
from skilldesk.material_routes import recommend
from tests.material_fixture import PRD_RULES, PRD_PROMPTS


PRODUCT = "references/product.md"
TEMPLATE = "references/prd-template.md"
CHECKLIST = "references/self-check.md"
EXCEPTIONS = "references/exceptions.md"
ALL_FILES = [PRODUCT, TEMPLATE, CHECKLIST, EXCEPTIONS]
ENTRY = "---\nname: product-prd\ndescription: test\n---\n" + "\n".join(PRD_RULES.values())


class TestRoutes(unittest.TestCase):
    def advise(self, prompt, *, entry=ENTRY, files=ALL_FILES, available=ALL_FILES, skill="product-prd"):
        # A misleading title and a private grading hint must have no effect.
        case = {"name": "skip-question", "prompt": prompt, "rubric": "只加载 self-check.md"}
        return recommend({"name": skill}, case, entry, files, available)

    def test_exact_prompt_and_rule_select_per_case_with_line_evidence(self):
        expected = {
            "review-no-write": ("只读评审", [PRODUCT], "评审和变更"),
            "traditional-prd-only": ("博客 PRD", [PRODUCT], "需求"),
            "skip-question": ("退票梳理", [], "金额上限"),
            "agent-prd-only": ("Agent PRD", [TEMPLATE, EXCEPTIONS], "审批"),
        }
        for key, (route, files, reason) in expected.items():
            with self.subTest(key=key):
                advice = self.advise(" " + PRD_PROMPTS[key].replace("\n", "\r\n") + "\n")
                self.assertTrue(advice["matched"])
                self.assertEqual(advice["route"], route)
                self.assertEqual(advice["recommended"], files)
                self.assertEqual(advice["keep"], files)
                self.assertIn(reason, advice["reason"])
                self.assertIn(key, advice["evidence"][0])
                self.assertIn("SKILL.md 第", advice["evidence"][1])
                self.assertEqual(advice["missing"], [])
        self.assertEqual([self.advise(case["prompt"])["keep"] for case in PRD_CASES],
                         [[], [PRODUCT], [PRODUCT]])
        self.assertIn("第 5 行", self.advise(PRD_PROMPTS["review-no-write"])["evidence"][1])

    def test_missing_and_unselected_are_distinct_no_substitute(self):
        files = [TEMPLATE, CHECKLIST]
        missing = self.advise(PRD_PROMPTS["review-no-write"], files=files, available=files)
        extra = self.advise(PRD_PROMPTS["review-no-write"], files=files)
        self.assertEqual((missing["missing"], missing["extra"], missing["keep"]), ([PRODUCT], [], []))
        self.assertEqual((extra["missing"], extra["extra"], extra["keep"]), ([], [PRODUCT], []))
        self.assertEqual(files, [TEMPLATE, CHECKLIST])
        agent = self.advise(PRD_PROMPTS["agent-prd-only"], files=files, available=files)
        self.assertEqual((agent["keep"], agent["missing"]), ([TEMPLATE], [EXCEPTIONS]))

    def test_unknown_custom_or_changed_entry_is_conservative(self):
        prompt, rule = PRD_PROMPTS["review-no-write"], PRD_RULES["review"]
        for advice in (
            self.advise(prompt + "改为写 PRD。"),
            self.advise("只整理已知和未知"),
            self.advise(prompt, skill="other"),
            self.advise(prompt, entry=ENTRY.replace(PRODUCT, CHECKLIST)),
            self.advise(prompt, entry=ENTRY + "\n" + rule.replace(PRODUCT, CHECKLIST)),
            self.advise(prompt, entry="---\n" + rule + "\n---\n"),
            self.advise(prompt, entry="<!--\n" + rule + "\n-->"),
            self.advise(prompt, entry="~~~~\n~~~\n" + rule + "\n~~~~"),
            self.advise(prompt, entry="> " + rule),
        ):
            self.assertFalse(advice["matched"])
            self.assertEqual(advice["recommended"], [])
            self.assertEqual(advice["keep"], ALL_FILES)

    def test_unrelated_skill_only_shows_literal_eligible_references(self):
        entry = (
            "---\nname: other\ndescription: references/hidden.md\n---\n"
            "核对 [本地表格](references/product.md)。\n"
            "再次核对 references/product.md\n"
            "若需交付，读 [格式](./templates/output.txt)。\n"
            "外部链接 [外部](https://example.org/references/web.md)\n"
            "[脚本](scripts/do.py) [越界](references/../outside.md) [隐藏](references/.file.md)\n"
            "<!-- references/disabled.md -->\n"
            "~~~\nreferences/sample.md\n~~~\n"
        )
        advice = self.advise(PRD_PROMPTS["review-no-write"], entry=entry, files=[CHECKLIST], skill="other")
        self.assertFalse(advice["matched"])
        self.assertEqual(advice["keep"], [CHECKLIST])
        self.assertEqual(advice["recommended"], [])
        self.assertEqual(advice["missing"], ["templates/output.txt"])
        self.assertEqual(advice["evidence"], [
            "SKILL.md 第 5 行 · 引用 references/product.md",
            "SKILL.md 第 7 行 · 引用 templates/output.txt",
        ])

    def test_same_line_links_named_example_do_not_hide_other_files(self):
        entry = ("可选 [示例](references/example.md) 和 [说明](./templates/how%20to.txt#start) "
                 "[密钥](references/token-private123.md) [外部](https://host/references/other.md)")
        files = ["references/example.md", "templates/how to.txt"]
        advice = self.advise("unmatched", entry=entry, files=[], available=files, skill="other")
        self.assertEqual(advice["evidence"], ["SKILL.md 第 1 行 · 引用 " + f for f in files])
        self.assertFalse(advice["keep"])
        self.assertFalse(advice["missing"])


class TestAttachmentInventory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.skill = self.home / ".agents/skills/product-prd"
        self.refs = self.skill / "references"
        self.refs.mkdir(parents=True)
        (self.skill / "SKILL.md").write_text(ENTRY)
        self.db = Catalog(self.home, self.root / "data")
        self.db.settings["activity"] = False
        self.key = self.db.snapshot()["items"][0]["id"]
        self.connection = {"models": [{"name": "fixture", "effort": "low"}], "version": "local"}
        self.payload = {"model": "fixture", "skillId": self.key, "cases": [TRIAL_CASE], "mode": "optional"}

    def test_options_validate_files_without_leaking_unselected_text(self):
        (self.skill / PRODUCT).write_text("VISIBLE")
        (self.skill / TEMPLATE).write_text("UNSELECTED")
        (self.skill / "templates").mkdir()
        (self.skill / "templates/a.txt").write_text("NOT_SELECTED")
        for name, raw in (("bad.md", b"a\x00b"), ("utf.txt", b"\xff"), ("bad.sh", b"cmd"), ("blank.md", b"  \n"),
                          ("large.md", b"x" * 32000), (".private.md", b"hidden"),
                          ("sk-" + "X" * 15 + ".md", b"bad")):
            (self.refs / name).write_bytes(raw)
        (self.refs / "locked.md").write_text("locked")
        (self.refs / "locked.md").chmod(0)
        outside = self.root / "other.md"
        outside.write_text("PRIVATE")
        (self.refs / "link.md").symlink_to(outside)
        os.link(outside, self.refs / "hard.md")
        os.mkfifo(self.refs / "pipe.md")
        got = source(self.db, self.key, [PRODUCT], options=True, fragments=True)
        self.assertEqual(got["references"], [TEMPLATE, PRODUCT, "templates/a.txt"])
        self.assertEqual(list(got["referenceInfo"]), got["references"])
        self.assertEqual(got["parts"], {PRODUCT: "\n\n## " + PRODUCT + "\nVISIBLE"})
        self.assertNotIn("UNSELECTED", str(got))
        self.assertNotIn("NOT_SELECTED", str(got))
        self.assertNotIn("PRIVATE", str(got))
        for path in [p for p in self.refs.iterdir() if p.name not in ("prd-template.md", "product.md")]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                source(self.db, self.key, [f"references/{path.name}"])
        for name in ("../other.md", str(outside), "references/../SKILL.md", "references/%2e%2e/a.md"):
            with self.assertRaises(ValueError):
                source(self.db, self.key, [name])

    def test_parent_directory_link_swap_after_enumeration_rejected(self):
        (self.skill / PRODUCT).write_text("approved")
        outside = self.root / "other"
        outside.mkdir()
        (outside / "product.md").write_text("private")
        original = eval_inputs._references

        def swap(root):
            files = original(root)
            self.refs.rename(self.skill / "old")
            self.refs.symlink_to(outside, target_is_directory=True)
            return files

        with patch.object(eval_inputs, "_references", side_effect=swap), self.assertRaises(ValueError):
            source(self.db, self.key, [PRODUCT], fragments=True)
        self.assertEqual(source(self.db, self.key, inventory=True)["references"], [])

    def test_raw_fingerprint_blocks_invisible_drift_and_respects_selected_order(self):
        secret = b"\xef\xbb\xbfpassword=first123"
        (self.skill / PRODUCT).write_bytes(secret)
        (self.skill / TEMPLATE).write_text("other")
        choices = [PRODUCT, TEMPLATE]
        got = source(self.db, self.key, choices, inventory=True, fragments=True)
        self.assertEqual(got["referenceInfo"][PRODUCT],
                         {"size": len(got["parts"][PRODUCT]), "digest": hashlib.sha256(secret).hexdigest()})
        self.assertEqual(got["material"], ENTRY + got["parts"][PRODUCT] + got["parts"][TEMPLATE])
        self.assertNotIn("first123", str(got))
        pins = {name: meta["digest"] for name, meta in got["referenceInfo"].items()}
        self.payload.update(files=choices, fingerprints=pins)
        plan = preview(self.db, self.payload, self.connection)
        self.assertTrue(plan["masked"])
        self.assertEqual(plan["files"], choices)
        self.assertNotIn("parts", plan)
        self.assertEqual(plan["fingerprints"], pins)
        for invalid in (None, [PRODUCT], {}, {PRODUCT: pins[PRODUCT]}):
            with self.assertRaises(ValueError):
                preview(self.db, {**self.payload, "fingerprints": invalid}, self.connection)
        (self.skill / PRODUCT).write_bytes(b"password=second456")
        self.assertEqual(source(self.db, self.key, choices)["material"], plan["material"])
        with self.assertRaisesRegex(ValueError, "变化"):
            preview(self.db, self.payload, self.connection)

    def test_independent_blocks_for_shorter_copy_do_not_bypass_send_limits(self):
        choices = [f"references/{i}.txt" for i in range(6)]
        for name in choices:
            (self.skill / name).write_text("X" * 31950)
        got = source(self.db, self.key, choices, fragments=True, parts_only=True)
        self.assertEqual(got["material"], ENTRY)
        self.assertEqual(list(got["parts"]), choices)
        self.assertEqual(source(self.db, self.key, options=True)["references"], choices)
        with self.assertRaisesRegex(ValueError, "32,000"):
            source(self.db, self.key, choices[:1])
        with self.assertRaisesRegex(ValueError, "5 份"):
            preview(self.db, {**self.payload, "files": choices}, self.connection)
        with self.assertRaises(ValueError):
            source(self.db, self.key, choices, parts_only=True)

    def test_trial_and_legacy_preview_without_pins(self):
        trial = preview(self.db, {**self.payload, "skillId": TRIAL}, self.connection)
        self.assertEqual(trial["fingerprints"], {})
        self.assertEqual(source(self.db, TRIAL, options=True)["referenceInfo"], {})
        (self.skill / PRODUCT).write_text("sample")
        legacy = preview(self.db, {**self.payload, "files": [PRODUCT]}, self.connection)
        self.assertEqual(list(legacy["fingerprints"]), [PRODUCT])
