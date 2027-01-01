"""Optional Playwright test of the full product; no connection to the live catalog."""
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest

from playwright.sync_api import sync_playwright

from server import Service
from skilldesk.demo import create_demo


class BrowserDemo(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.demo=create_demo(Path(tmp.name))
        self.server=Service(0,None,self.demo)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.shutdown)
        driver=sync_playwright().start()
        self.addCleanup(driver.stop)
        browser=driver.chromium.launch(headless=True)
        self.addCleanup(browser.close)
        self.ui=browser.new_page(viewport={"width":1300,"height":850}, reduced_motion="reduce")
        self.ui.set_default_timeout(6000)
        self.errors=[]
        self.ui.on("pageerror",lambda e:self.errors.append(str(e)))
        self.ui.on("response",lambda r:self.errors.append(str(r.status)) if r.status>=400 else None)
        self.ui.goto(self.server.url)
        self.ui.wait_for_selector(".agent-card")
        self.assertIn("演示", self.ui.title())

    def tearDown(self):
        self.assertEqual(self.errors,[])

    def do(self, key, ident=None, within="body"):
        selector=f'{within} [data-do="{key}"]'
        if ident:
            selector+=f'[data-id="{ident}"]'
        self.ui.locator(selector).first.click()

    def go(self, page):
        if self.ui.viewport_size["width"]<=970:
            self.do("menu",within="#main")
        self.do("page",page,"#sidebar")

    def close(self):
        self.ui.keyboard.press("Escape")

    def apply(self):
        self.do("apply",within="#modal")
        self.do("go-history",within="#modal")
        self.ui.wait_for_selector(".history")

    def undo(self):
        self.do("undo")
        self.do("confirm-undo")
        self.ui.wait_for_selector('#modal-title:text("已恢复")')
        self.close()

    def count(self, agent):
        return int(self.ui.locator(f".agent-card.{agent} .number strong").inner_text())

    def test_scene_switch_and_history(self):
        ui=self.ui
        totals = {a:self.count(a) for a in ("codex","claude","gemini")}
        self.go("scenes")
        self.do("edit-scene","starter0")
        self.assertEqual(ui.locator("[data-scene-agent=codex]:checked").count(),2)
        ui.fill("#sceneName","工作日")
        self.do("save-scene")
        ui.locator(".scene").filter(has_text="工作日").locator("[data-do=load-scene]").click()
        ui.wait_for_selector(".preview-after")
        self.assertIn("2 项",ui.locator(".preview-after").inner_text())
        self.assertFalse(self.demo.board.history())
        self.apply()
        self.go("library")
        self.assertEqual(self.count("codex"),2)
        self.assertEqual(self.count("claude"),totals["claude"])
        self.assertEqual(self.count("gemini"),totals["gemini"])
        ui.fill("#query","lark-doc")
        ui.locator(".skill-row [data-agent=codex]").click()
        self.do("preview",within="#pending")
        self.assertIn("lark-shared",ui.locator(".preview .note.warn").inner_text())
        self.apply()
        self.go("library")
        self.assertEqual(self.count("codex"),3)
        self.go("history")
        self.undo()
        self.undo()
        self.go("library")
        self.assertEqual(self.count("codex"),totals["codex"])

    def test_batch_and_annotations(self):
        ui=self.ui
        self.do("lark-manage","codex")
        self.do("set-lark","doc")
        self.do("preview",within="#pending")
        ui.wait_for_selector(".change-row")
        text=ui.locator(".change-group").inner_text()
        self.assertIn("lark-drive",text)
        self.assertIn("lark-sheets",text)
        self.assertFalse(ui.locator(".preview .note.warn").count())
        self.close()
        self.do("discard")
        ui.fill("#query","model-eval")
        ui.locator(".skill-row .cell-name").click()
        self.do("star",within="#panel")
        ui.wait_for_selector("#panel .starred")
        self.do("panel-tab","edit")
        ui.fill("input[name=purpose]","快速选型")
        ui.fill("input[name=alias]","模型 <sample>")
        ui.select_option("select[name=intent]","reserve")
        ui.click("#edit-meta button[type=submit]")
        ui.wait_for_selector("#panel .summary-section")
        self.assertIn("<sample>",ui.locator("#drawer-title").inner_text())
        self.assertFalse(ui.locator("sample").count())
        self.do("panel-tab","raw")
        self.assertIn("model-eval",ui.locator("#panel .raw").inner_text())
        self.close()
        self.go("favorites")
        self.assertIn("快速选型",ui.locator(".cell-purpose").inner_text())
        self.go("audit")
        self.do("compare")
        ui.wait_for_selector("#modal.compare")
        self.close()
        self.do("dismiss")
        self.do("reset-dismissed")
        self.go("rules")
        ui.locator(".rule-item").first.click()
        self.do("panel-tab","raw")
        ui.wait_for_selector(".raw")
        self.close()
        self.go("settings")
        ui.locator("[data-setting=activity]").uncheck()
        self.do("save-settings")
        ui.wait_for_selector("#toast")
        self.assertFalse(self.demo.settings["activity"])

    def test_responsive_and_theme(self):
        for width in (1280, 981, 760, 540, 390, 320):
            self.ui.set_viewport_size({"width":width,"height":860})
            for page in ("library","audit","settings","usage","scenes"):
                self.go(page)
                if page=="usage":
                    # Reading local reports replaces the initial rows. Measure the final grid.
                    self.ui.wait_for_selector(".life-tokens")
                self.assertTrue(self.ui.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
                if page=="usage":
                    positions = self.ui.locator(".usage-row[data-open]").first.evaluate(
                        "row => [...row.children].map(el => el.getBoundingClientRect().left)")
                    self.assertGreater(positions[-1], positions[2], f"{width}px column positions: {positions}")
            self.do("edit-scene","starter0")
            self.assertTrue(self.ui.locator(".pick-agent input").first.evaluate(
                "el => el.getBoundingClientRect().width < 22"))
            self.ui.locator(".pick-agent input[value=gemini]").check()
            self.ui.wait_for_selector("[data-scene-agent=gemini]")
            self.close()
        self.go("settings")
        self.do("theme","dark")
        self.assertEqual(self.ui.locator("html").get_attribute("data-theme"),"dark")


if __name__=="__main__":
    unittest.main()
