"""Two local windows reviewing one report, with no model or live library access.

Optional Playwright check, kept out of dependency-free test discovery:
python3 -B -m unittest tests.test_concurrent_review.ConcurrentReview.browser_windows
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skilldesk.catalog import Catalog
from skilldesk.evaluation import Reports
from tests.test_lifecycle import fixture, record


class ConcurrentReview(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="shelf-review-")
        self.addCleanup(tmp.cleanup)
        blocked = patch("skilldesk.evaluation.Codex", side_effect=AssertionError("offline only"))
        blocked.start()
        self.addCleanup(blocked.stop)
        self.a, key = fixture(Path(tmp.name).resolve())
        self.b = Catalog(self.a.home, self.a.data)
        self.key = record(self.a, key, ("", "better"))["id"]
        store = Reports(self.a.data)
        self.path = store.path_for(self.key)
        self.inputs = store.inputs_path(self.key)
        self.first = self.read(self.a)
        self.second = self.read(self.b)

    def read(self, window):
        return window.request("eval-report", {"id": self.key})["cases"]

    def save(self, window, snapshot, index, review, note):
        expected = {field: snapshot[index][field] for field in ("review", "note")}
        return window.request("eval-review", {"id": self.key, "index": index, "review": review,
                                              "note": note, "expected": expected})["cases"]

    def test_stale_verdict_does_not_erase_reason_or_change_history(self):
        original = self.inputs.read_bytes()
        saved = self.save(self.a, self.first, 0, "worse", "遗漏条件")
        before, timestamp = self.path.read_bytes(), self.path.stat().st_mtime_ns
        with self.assertRaisesRegex(ValueError, "重新加载本题"):
            self.save(self.b, self.second, 0, "better", "")
        self.assertEqual((self.path.read_bytes(), self.path.stat().st_mtime_ns), (before, timestamp))
        fresh = self.read(self.b)
        self.assertEqual(fresh, saved)
        self.assertEqual((fresh[0]["review"], fresh[0]["note"]), ("worse", "遗漏条件"))
        self.assertEqual(fresh[1], self.first[1])
        result = self.save(self.b, fresh, 0, "same", "核对后重判")
        self.assertEqual(result, self.read(self.a))
        self.assertEqual((result[0]["review"], result[0]["note"]), ("same", "核对后重判"))
        self.assertEqual(self.inputs.read_bytes(), original)
        for side in ("baseline", "withSkill"):
            self.assertEqual(result[0][side], self.first[0][side])

    def test_note_only_and_verdict_only_changes_each_conflict(self):
        latest = self.save(self.a, self.first, 1, "better", "仅补备注")
        with self.assertRaisesRegex(ValueError, "其他窗口"):
            self.save(self.b, self.second, 1, "same", "")
        refreshed = self.read(self.b)
        final = self.save(self.a, latest, 1, "", "仅补备注")
        with self.assertRaisesRegex(ValueError, "其他窗口"):
            self.save(self.b, refreshed, 1, "better", "另一条备注")
        self.assertEqual(self.read(self.b), final)

    def test_stale_report_can_still_review_another_question(self):
        saved = self.save(self.a, self.first, 0, "worse", "遗漏条件")
        merged = self.save(self.b, self.second, 1, "same", "两份回答相当")
        self.assertEqual(merged[0], saved[0])
        self.assertEqual((merged[1]["review"], merged[1]["note"]), ("same", "两份回答相当"))
        self.assertEqual(self.read(self.a), merged)

    def test_exclusive_lock_precedes_conflict_check(self):
        saved = self.save(self.a, self.first, 0, "worse", "遗漏条件")
        with Reports(self.a.data).exclusive():
            with self.assertRaisesRegex(ValueError, "评测正在进行"):
                self.save(self.b, self.second, 0, "better", "")
        with self.assertRaisesRegex(ValueError, "重新加载本题"):
            self.save(self.b, self.second, 0, "better", "")
        self.assertEqual(self.read(self.b), saved)

    def test_only_omitting_expected_uses_legacy_api(self):
        request = {"id": self.key, "index": 0, "review": "better", "note": "旧版备注"}
        for malformed in (None, [], {"review": ""}, {"note": ""}, {"review": "", "note": False},
                          {"review": "bad", "note": ""}, {"review": "", "note": "", "extra": 1}):
            with self.subTest(expected=malformed), self.assertRaisesRegex(ValueError, "原复核信息无效"):
                self.a.request("eval-review", {**request, "expected": malformed})
        self.assertEqual(self.read(self.b), self.second)
        self.a.request("eval-review", request)
        with self.assertRaisesRegex(ValueError, "其他窗口"):
            self.save(self.b, self.second, 0, "same", "")
        case = self.read(self.b)[0]
        self.assertEqual((case["review"], case["note"]), ("better", "旧版备注"))

    def browser_windows(self):
        import threading
        from playwright.sync_api import expect, sync_playwright
        from server import Service
        from skilldesk.demo import create_demo

        server = Service(0, self.a, create_demo(self.a.home.parent / "demo"))
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        driver = sync_playwright().start()
        self.addCleanup(driver.stop)
        browser = driver.chromium.launch(headless=True)
        self.addCleanup(browser.close)
        context = browser.new_context(reduced_motion="reduce")
        errors, writes = [], []
        context.route("**/*", lambda route: route.continue_() if
                      route.request.url.startswith(server.origin + "/") else route.abort())
        a, b = context.new_page(), context.new_page()
        b.set_viewport_size({"width": 390, "height": 844})
        b.emulate_media(color_scheme="dark")
        for page in (a, b):
            page.set_default_timeout(4000)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("response", lambda response: writes.append(response.status) if
                    response.url.endswith("/eval-review") else None)
            page.goto(server.url + "#evaluation/report/" + self.key)
            page.wait_for_selector("#ev-note")

        def grade(page, name):
            return page.locator(f'[data-do="ev-grade"][data-id="{name}"]')

        a.fill("#ev-note", "遗漏条件")
        grade(a, "worse").click()
        expect(grade(a, "worse")).to_have_attribute("aria-pressed", "true")
        grade(b, "better").click()
        expect(b.locator(".ev-review")).to_contain_text("其他窗口")
        expect(grade(b, "better")).to_have_attribute("aria-pressed", "true")
        expect(b.locator("#ev-note")).to_have_value("")
        b.fill("#ev-note", "我的草稿 <b>保留</b>")
        b.click('[data-do="ev-index"][data-id="1"]')
        expect(grade(b, "better")).to_have_attribute("aria-pressed", "true")
        b.fill("#ev-note", "第二题独立备注")
        b.click('[data-do="ev-note"]')
        expect(b.locator('[data-do="ev-note"]')).to_have_text("已保存")
        b.click('[data-do="ev-index"][data-id="0"]')
        expect(b.locator("#ev-note")).to_have_value("我的草稿 <b>保留</b>")
        b.click('[data-do="ev-review-reload"]')
        expect(b.locator(".ev-review")).to_contain_text("遗漏条件")
        expect(grade(b, "better")).to_have_attribute("aria-pressed", "true")
        self.assertTrue(b.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        self.assertEqual(writes, [200, 409, 200])
        self.assertEqual(self.read(self.b)[0]["review"], "worse")

        # A second edit after B reloads must still require another explicit decision.
        a.fill("#ev-note", "遗漏条件和日期")
        a.click('[data-do="ev-note"]')
        expect(a.locator('[data-do="ev-note"]')).to_have_text("已保存")
        b.click('[data-do="ev-note"]')
        b.click('[data-do="ev-review-reload"]')
        expect(b.locator(".ev-review")).to_contain_text("遗漏条件和日期")
        b.click('[data-do="ev-note"]')
        expect(b.locator('[data-do="ev-note"]')).to_have_text("已保存")
        a.fill("#ev-note", "放弃该草稿")
        grade(a, "same").click()
        a.click('[data-do="ev-review-reload"]')
        expect(a.locator(".ev-review")).to_contain_text("我的草稿 <b>保留</b>")
        a.click('[data-do="ev-review-discard"]')
        expect(a.locator("#ev-note")).to_have_value("我的草稿 <b>保留</b>")
        expect(grade(a, "better")).to_have_attribute("aria-pressed", "true")
        self.assertEqual(writes, [200, 409, 200, 200, 409, 200, 409])
        self.assertEqual([(c["review"], c["note"]) for c in self.read(self.a)],
                         [("better", "我的草稿 <b>保留</b>"), ("better", "第二题独立备注")])
        self.assertFalse(errors)


if __name__ == "__main__":
    unittest.main()
