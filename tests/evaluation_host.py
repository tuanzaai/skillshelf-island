"""Temporary UI fixture for IslandSmoke --eval-fixture. Never shipped in the app."""
from pathlib import Path
import signal
import sys
import tempfile
import threading
import uuid
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))
from server import Service
from skilldesk.demo import create_demo
from skilldesk.codex_eval import Stopped
if __package__:
    from .material_fixture import PRD_PROMPTS, PRD_RULES
else:
    # IslandSmoke starts this file from the built app's Resources directory.
    # Only the test fixture lives next to this script, all product imports stay in the app.
    from material_fixture import PRD_PROMPTS, PRD_RULES


class Fixture:
    def __init__(self, home, stop=None):
        self.stop = stop

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def probe(self):
        return {"models": [{"name": "fixture-only", "default": True, "effort": "low"}],
                "account": "test", "windows": [], "version": "test"}

    def run_turn(self, plan, case, supply, out):
        out.update(submitted=True, thread=uuid.uuid4().hex, turn="sample")
        self.on_submitted()
        if self.stop.wait(18 if plan["mode"] == "optional" and not supply else .25):
            out["partial"] = "未完成的首答"
            raise Stopped()
        out.update(answer="界面测试样本 · " + ("待确认" if supply else "未标记") + "\n<em>不可执行</em>",
                   isolated=True, verified=True, loaded=supply,
                   model="fixture-only", version="fixture", usage={"inputTokens": 10, "outputTokens": 2, "totalTokens": 12})
        if plan.get("proposal"):
            out["answer"] = plan["material"] + "\n已在临时库核对修订内容。\n"
        if plan.get("pair") and "复测用虚构模板" in plan["material"]:
            out["usage"].update(inputTokens=20, totalTokens=22)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="skillshelf-ui-") as folder:
        root = Path(folder)
        (root / "one").mkdir()
        (root / "two").mkdir()
        first, second = create_demo(root / "one"), create_demo(root / "two")
        first.demo = False
        directory = first.home / ".agents/skills/product-prd/references"
        directory.mkdir(exist_ok=True)
        (directory / "prd-template.md").write_text("复测用虚构模板")
        (directory / "self-check.md").write_text("复测用虚构检查表")
        (directory / "product.md").write_text("虚构需求与评审指南")
        (directory / "exceptions.md").write_text("虚构异常指南")
        entry = directory.parent / "SKILL.md"
        entry.write_text(entry.read_text() + "\n".join(PRD_RULES.values()) + "\n")
        for name, prompt in PRD_PROMPTS.items():
            folder = directory.parent / "evals" / name
            folder.mkdir(parents=True)
            (folder / "prompt.md").write_text(prompt)
        # No installed client is reachable through this test service.
        with patch("skilldesk.evaluation.Codex", Fixture), patch("skilldesk.catalog.client_list", side_effect=AssertionError):
            with Service(0, first, second) as service:
                signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=service.shutdown, daemon=True).start())
                print(service.url, flush=True)
                service.serve_forever(poll_interval=.1)
                if first.evaluations:
                    first.evaluations.close()
