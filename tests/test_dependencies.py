from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skilldesk.dependencies import declarations, executables, impacts
from skilldesk.demo import create_demo


class DependencyTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = create_demo(self.root)

    def test_only_plain_names(self):
        self.assertEqual(declarations({}, {"requires":{"skills":["other","other","../../path"],
            "bins": ["safe-tool","/not/a/tool","name; print","$(x)",None]}}),
            {"requiredSkills":["other"],"requiredTools":["safe-tool"]})
        self.assertFalse(declarations({"requires":[]},{}))
        self.assertEqual(declarations({},{"requires":{"skills":"['x','y']"}})["requiredSkills"],["x","y"])

    def test_command_is_only_detected(self):
        executable = self.root / ".local/bin/test-tool"
        executable.parent.mkdir(parents=True)
        marker = self.root / "must-not-exist"
        executable.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
        executable.chmod(0o700)
        items=[{"requiredTools":["test-tool"]}]
        self.assertEqual(executables(self.root,items),{"test-tool":str(executable)})
        self.assertFalse(executables(self.root,items,demo=True))
        self.assertFalse(marker.exists())

    def test_impacts_are_platform_scoped(self):
        snap = self.app.snapshot()
        by_name={x["name"]:x["id"] for x in snap["items"]}
        def off(name):
            return {"agent":"codex","state":"off","id":by_name[name]}
        warning = self.app.request("preview",{"revision":snap["revision"],"changes":[off("lark-shared")]})
        self.assertEqual(warning["impacts"][0]["users"],["lark-doc"])
        self.assertEqual(warning["impacts"][0]["agent"],"codex")
        self.assertEqual(len(warning["changes"]),1)
        safe = self.app.request("preview",{"revision":snap["revision"],
                                "changes":[off("lark-shared"),off("lark-doc")]})
        self.assertFalse(safe["impacts"])

    def test_dependency_metadata_without_pyyaml(self):
        with patch("skilldesk.scan.yaml",None):
            item=next(x for x in self.app.snapshot()["items"] if x["name"]=="lark-doc")
            self.assertEqual(item["requiredSkills"],["lark-shared"])

    def test_preview_not_based_on_stale_neighbouring_state(self):
        snap = self.app.snapshot()
        x=next(x for x in snap["items"] if x["name"]=="lark-doc")
        (self.app.home/".codex/config.toml").write_text("")
        with self.assertRaisesRegex(ValueError,"重新扫描"):
            self.app.request("preview",{"revision":snap["revision"],
                              "changes":[{"id":x["id"],"agent":"codex","state":"off"}]})
