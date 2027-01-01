"""Optional headless interaction checks using only two disposable local libraries."""
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from server import Service
from skilldesk.demo import create_demo
from skilldesk.evaluation import Reports
from tests.test_lifecycle import fixture, record


class LifecycleBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        cls.browser = driver.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        tmp = TemporaryDirectory(prefix="shelf-usage-ui-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.demo = create_demo(root / "demo")
        self.skills = {x["name"]: x["id"] for x in self.demo.snapshot()["items"] if x["scope"] == "user"}
        self.local, self.key = fixture(root / "readonly", read_only=True)
        self.older = record(self.local, self.key)
        self.latest = record(self.local, self.key, ["better", ""], model="pending-model")
        forbidden = patch("skilldesk.evaluation.Codex", side_effect=AssertionError("no client allowed"))
        forbidden.start()
        self.addCleanup(forbidden.stop)
        self.server = Service(0, self.local, self.demo)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.ui = self.browser.new_page(viewport={"width": 390, "height": 844}, color_scheme="dark",
                                        reduced_motion="reduce")
        self.addCleanup(self.ui.close)
        self.ui.set_default_timeout(4000)
        self.errors = []
        self.ui.on("pageerror", lambda e: self.errors.append(str(e)))
        self.ui.on("response", lambda r: self.errors.append(r.status) if r.status >= 400 else None)
        self.ui.on("request", lambda r: self.errors.append("unexpected request") if
                   not r.url.startswith(self.server.origin + "/") or r.url.endswith(
                       ("/eval-connect", "/eval-start", "/apply", "/eval-review")) else None)

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def fits(self, selector):
        self.assertTrue(self.ui.locator(selector).first.evaluate(
            "node => node.scrollWidth <= node.clientWidth + 1 && document.documentElement.scrollWidth <= innerWidth"))

    def go(self, suffix):
        self.ui.goto(self.server.origin + suffix)
        self.ui.wait_for_selector(".layout")

    def test_attachments_platform_links_and_routes(self):
        page = self.ui
        self.go("/demo#usage//claude")
        page.wait_for_selector('[data-do=analytics][data-id=claude].active')
        self.assertIn("按名称调用", page.locator(".analytics").inner_text())
        self.assertFalse(page.locator("#panel").is_visible())
        page.click("[data-do=analytics][data-id=codex]")
        page.wait_for_selector(".life-tokens")
        self.fits(".analytics")
        key = self.skills["product-prd"]
        row = page.locator(f'.usage-row[data-open="{key}"]')
        self.assertIn("正文 2 · 资料 2 · 同轮 1", row.inner_text())
        row.locator("[data-do=life-references]").click()
        page.wait_for_selector("#panel details.life-references[open] .life-reference")
        self.assertEqual(page.locator(".life-reference").count(), 2)
        text = page.locator(".life-references").inner_text()
        for phrase in ("references/brief.md", "references/product.md", "不能相加"):
            self.assertIn(phrase, text)
        self.fits(".drawer-scroller")
        expect(page.locator(".life-reference").first).to_be_in_viewport()
        page.keyboard.press("Escape")
        page.goto(self.server.origin + "/demo#usage/" + self.skills["review-notes"] + "/codex")
        page.wait_for_selector("#panel p.life-references")
        self.assertIn("仍可能", page.locator("#panel p.life-references").inner_text())
        page.keyboard.press("Escape")
        page.goto(self.server.origin + "/demo#usage//gemini")
        page.wait_for_selector('[data-do=analytics][data-id=gemini].active')
        self.assertFalse(page.locator("#panel").is_visible())

    def test_queue_search_reversible_plan_defer_and_compare(self):
        page = self.ui
        self.go("/demo#usage")
        page.click('#main [data-do=page][data-id=lifecycle]')
        page.wait_for_selector(".life-row")
        self.assertEqual(page.locator("html").get_attribute("data-theme"), "dark")
        self.assertNotIn("证据不足", page.locator(".life-queue").inner_text())
        self.assertIn("引用路径已失效", page.locator(".life-queue").inner_text())
        self.assertEqual(page.locator(".life-queue [data-do=evaluate]").count(), 0)
        for width in (390, 1024, 1320, 320, 390):
            page.set_viewport_size({"width": width, "height": 844})
            self.fits(".life-queue")
        page.select_option("#lifeCategory", "duplicate")
        page.fill("#query", "product-prd")
        self.assertEqual(page.locator(".life-row").count(), 2)
        page.locator(".life-row [data-do=compare]").first.click()
        page.wait_for_selector("#modal.compare")
        page.keyboard.press("Escape")
        page.select_option("#lifeCategory", "")
        page.fill("#query", "review-notes")
        page.click(".life-row [data-do=health-detail]")
        page.wait_for_selector('#panel [data-do=panel-tab][data-id=health].active')
        page.click('#panel [data-do=panel-tab][data-id=info]')
        page.wait_for_selector("#panel .life-value")
        self.assertIn("质量证据不足", page.locator(".life-value").inner_text())
        page.click("#panel [data-intent=reserve]")
        page.wait_for_selector("#panel [data-intent=undo]")
        page.keyboard.press("Escape")
        page.click("[data-do=life-filter][data-id=marked]")
        page.click(".life-row [data-intent=undo]")
        page.wait_for_selector(".life-row", state="detached")
        page.click("[data-do=life-filter][data-id=all]")
        page.click(".life-row [data-do=life-later]")
        page.wait_for_selector(".life-row :text('恢复查看')")
        page.reload()
        page.click("[data-do=life-filter][data-id=later]")
        self.assertEqual(page.locator(".life-row").count(), 1)
        page.click(".life-row [data-do=life-later]")
        page.wait_for_selector(".life-row", state="detached")
        self.assertNotIn("laterUntil", self.demo.annotations[self.skills["review-notes"]])
        self.assertFalse(self.demo.board.history())
        self.assertFalse(self.local.annotations)

    def test_readonly_clicks_latest_action_and_opens_earlier_evidence(self):
        page = self.ui
        self.go("/#usage")
        page.wait_for_selector(".life-tokens")
        self.assertIn("96 Token", page.locator(".life-tokens").inner_text())
        page.click("#main [data-do=page][data-id=lifecycle]")
        page.wait_for_selector(".life-row")
        self.assertEqual(page.locator(".life-row [data-do=life-report]").get_attribute("data-id"), self.latest["id"])
        page.locator(".life-row [data-do=detail]").first.click()
        page.wait_for_selector("#panel .life-value")
        self.assertEqual(page.locator(".life-value [data-do=life-report]").first.get_attribute("data-id"),
                         self.older["id"])
        self.assertEqual(page.locator("[data-do=life-intent], [data-do=life-later], #panel [data-do=evaluate]").count(), 0)
        page.keyboard.press("Escape")
        page.click(".life-row [data-do=life-report]")
        page.wait_for_selector(".ev-report")
        self.assertIn("pending-model", page.locator(".ev-report").inner_text())
        page.go_back()
        page.wait_for_selector(".life-row")
        self.assertEqual(page.locator("[data-do=life-later]").count(), 0)

    def test_shared_dependency_group_scope_and_search(self):
        for name in ("lark-alpha", "lark-beta"):
            path = self.demo.home / ".codex/skills" / name / "SKILL.md"
            path.parent.mkdir(parents=True)
            path.write_text(f"---\nname: {name}\ndescription: sample {name}\nmetadata:\n"
                            "  requires:\n    skills: [\"archive\"]\n---\nLocal only.\n")
        self.demo.request("refresh", {})
        self.go("/demo#lifecycle")
        page = self.ui
        group = page.locator(".life-stack")
        expect(group).to_have_count(1)
        expect(group).to_contain_text("飞书套件 · 2 份")
        expect(group).to_contain_text("Codex · archive 已关闭")
        expect(group).to_have_attribute("aria-expanded", "false")
        self.fits(".life-stack")
        for width in (320, 390, 768, 1024, 1280):
            page.set_viewport_size({"width": width, "height": 820})
            self.fits(".life-queue")
        group.click()
        expect(group).to_have_attribute("aria-expanded", "true")
        for name in ("lark-alpha", "lark-beta"):
            expect(page.locator(".life-row", has_text=name)).to_have_count(1)
        group.click()
        page.fill("#query", "lark-alpha")
        expect(group).to_have_count(0)
        expect(page.locator(".life-row")).to_have_count(1)
        page.fill("#query", "")
        page.select_option("#lifeScope", "plugin")
        expect(page.locator(".life-row")).to_have_count(1)
        expect(page.locator(".life-row")).to_contain_text("插件")
        plugin_id = page.locator(".life-row").get_attribute("data-id")
        page.select_option("#lifeScope", "all")
        expect(group).to_have_count(1)
        expect(page.locator(f'.life-row[data-id="{plugin_id}"]')).to_have_count(1)

    def test_original_review_does_not_override_current_evidence(self):
        storage = Reports(self.local.data)
        storage.inputs_path(self.older["id"]).unlink()
        case = self.older["cases"][0]
        case["baseline"]["usage"] = {"inputTokens": -120, "totalTokens": 12}
        case["withSkill"]["usage"] = {"inputTokens": 10, "totalTokens": 12}
        storage.save(self.older)
        self.go("/#evaluation/report/" + self.older["id"])
        page = self.ui
        page.wait_for_selector(".ev-conclusion")
        text = page.locator(".ev-report").inner_text()
        self.assertIn("提供后更好 2", text)
        for phrase in ("支持保留", "增加 130", "-120"):
            self.assertNotIn(phrase, text)
        self.assertIn("用量未知", text)
        self.fits(".ev-conclusion")
        page.click(".ev-conclusion [data-do=detail]")
        page.wait_for_selector("#panel[open] .life-value")
        self.assertNotIn("支持保留", page.locator("#panel .life-value").inner_text())
        page.keyboard.press("Escape")
        page.click(".ev-report [data-do=ev-inputs]")
        page.wait_for_selector(".ev-inputs")
        self.assertIn("未找到可靠输入", page.locator(".ev-inputs").inner_text())
        self.assertEqual(page.locator(".ev-answer > pre").count(), 2)
        self.assertFalse(storage.inputs_path(self.older["id"]).exists())

    def test_demo_opens_evaluation_and_copy_without_starting_jobs(self):
        key = self.skills["product-prd"]
        for action, selector in [("evaluate", ".ev-question"), ("maintain", ".up-page")]:
            self.go("/demo#lifecycle/" + key)
            self.ui.wait_for_selector("#panel .life-value")
            self.ui.click("#panel [data-do=" + action + "]")
            self.ui.wait_for_selector("#evaluation " + selector)
            self.assertIn("product-prd", self.ui.locator("#evaluation").inner_text())
        self.assertFalse((self.demo.data / "evaluations").exists())
