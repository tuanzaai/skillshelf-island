"""End-to-end catalog tests in the same isolated home as the demo."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skilldesk.catalog import Catalog
from skilldesk.demo import create_demo


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.c = create_demo(self.dir)
        self.first = self.c.request("library", {})
        self.prd = self.entry("product-prd")
        self.change = {"id": self.prd["id"], "agent": "codex", "state": "off"}

    def entry(self, name):
        return next(i for i in self.first["items"] if i["name"] == name)

    def contents(self):
        return {str(f): f.read_bytes() for f in self.c.home.rglob("*") if f.is_file()}

    def request(self, action, **data):
        data.setdefault("revision", self.first["revision"])
        return self.c.request(action, data)

    def test_initial_read_and_preview_never_write(self):
        before = self.contents()
        self.assertFalse(self.c.data.exists())
        detail = self.request("detail", id=self.prd["id"])
        self.assertIn("name: product-prd", detail["body"])
        self.assertEqual(detail["git"], {})
        self.assertEqual(len(self.prd["entries"]), 2)
        preview = self.request("preview", changes=[self.change])
        self.assertEqual(preview["changes"][0]["file"], str(self.c.home / ".codex/config.toml"))
        self.assertEqual(before, self.contents())
        self.assertFalse(self.c.data.exists())
        self.assertTrue(all("body" not in i for i in self.first["items"]))

    def test_confirmation_drift_and_replay(self):
        before = self.contents()
        p = self.request("preview", changes=[self.change])
        with self.assertRaises(ValueError):
            self.request("apply", token=p["token"], confirm="true")
        with self.assertRaises(ValueError):
            self.request("apply", token="wrong", confirm=True)
        self.assertEqual(before, self.contents())
        after = self.request("apply", token=p["token"], confirm=True)
        actual = after["states"][self.prd["id"]]
        self.assertEqual([actual[a]["state"] for a in ("codex","gemini","claude")], ["off","on","on"])
        with self.assertRaises(ValueError):
            self.request("apply", token=p["token"], confirm=True)
        args = {"revision": after["revision"], "id": after["history"][0]["id"]}
        with self.assertRaises(ValueError):
            self.c.request("undo", args)
        restored = self.c.request("undo", {**args, "confirm": True})
        self.assertTrue(restored["history"][0]["undone"])
        self.assertEqual(before, self.contents())

    def test_preview_invalidation_on_refresh_or_change(self):
        p = self.request("preview", changes=[self.change])
        self.request("refresh")
        with self.assertRaises(ValueError):
            self.request("apply", token=p["token"], confirm=True)
        p = self.request("preview", changes=[self.change], revision=self.c.snapshot()["revision"])
        config = self.c.home / ".codex/config.toml"
        config.write_text(config.read_text() + "\n# User edit\n")
        with self.assertRaises(ValueError):
            self.request("apply", token=p["token"], revision=self.c.snapshot()["revision"], confirm=True)
        self.assertIn("# User edit", config.read_text())

    def test_malformed_requests_and_protected_entries(self):
        for changes in ([], [None], [self.change]*2, [dict(self.change, state="trash")],
                        [dict(self.change, id=self.entry("roadmap")["id"])],
                        [dict(self.change, id=self.entry("AGENTS.md")["id"])],
                        [dict(self.change, id=self.entry("review-kit")["id"])]):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.request("preview", changes=changes)
        with self.assertRaises(ValueError):
            self.c.request("library", [])
        for key in (None,"","../../etc/passwd", "a"*300):
            with self.assertRaises(ValueError):
                self.request("detail",id=key)

    def test_comparison_and_stale_source(self):
        ids = [i["id"] for i in self.first["items"] if i["name"] == "archive"]
        compare = self.request("compare",a=ids[0],b=ids[1])
        self.assertFalse(compare["same"])
        self.assertTrue(compare["lines"])
        self.assertTrue(compare["resources"]["available"])
        item = self.entry("archive")
        f = Path(item["path"])
        f.write_text("new file\n")
        with self.assertRaises(ValueError):
            self.request("detail",id=item["id"])
        f.unlink()
        f.symlink_to(self.prd["path"])
        with self.assertRaises(ValueError):
            self.request("compare",a=ids[0],b=ids[1])

    def test_annotations_scenes_and_dismissal(self):
        original=self.contents()
        ident = self.prd["id"]
        fields={"favorite":True,"alias":"工作 PRD","purpose":"整理需求","origin":"Codex",
                "note":"v2","intent":"reserve","started":"2020-02-29","tags":"交付"}
        self.request("annotate",id=ident,value=fields)
        self.request("annotate",id=ident,value={"intent":"regular"})
        self.request("dismiss", key="risk@1")
        args={"name":"产品","targets":{"codex":[ident,ident],"gemini":[]}}
        result=self.request("scene",**args)
        scene=result["scenes"][0]
        self.assertEqual(scene["targets"],{"codex":[ident],"gemini":[]})
        cloned = Catalog(self.c.home,self.c.data,demo=True).snapshot()
        self.assertEqual(cloned["annotations"][ident],{**fields,"intent":"regular"})
        self.assertEqual(cloned["scenes"],result["scenes"])
        self.assertEqual(cloned["dismissed"],["risk@1"])
        for change in (args,{**args,"name":" "},dict(name="a",targets={"other":[ident]}),
                       dict(name="b",targets={"codex":[]}),
                       dict(name="c",targets={"codex":[self.entry("roadmap")["id"]]})):
            with self.assertRaises(ValueError):
                self.request("scene",**change)
        self.assertFalse(self.request("scene",id=scene["id"],delete=True)["scenes"])
        self.assertFalse(self.request("dismiss",key="",clear=True)["dismissed"])
        self.assertEqual(self.contents(),original)
        self.assertEqual(self.c.file.stat().st_mode & 0o777, 0o600)

    def test_invalid_metadata_rejected(self):
        for value in ({"favorite":"yes"},{"started":"2025-02-30"},{"started":"2999-01-01"},
                      {"intent":"unknown"},{"note":"x"*1001},{"purpose":"x"*200}):
            with self.assertRaises(ValueError):
                self.request("annotate",id=self.prd["id"],value=value)
        self.assertFalse(self.c.data.exists())

    def test_settings_scoping_and_privacy(self):
        for path in ("~","~/","~/../","~/non-existent","/etc","/Volumes/link/secret"):
            with self.assertRaises(ValueError):
                self.request("settings",projects=[path])
        alias = self.c.home / "escape"
        alias.symlink_to(self.dir, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.request("settings",projects=["~/escape"])
        result = self.request("settings",projects=[],plugins=False,activity=False)
        self.assertFalse(any(i["scope"] in ("plugin","project") for i in result["items"]))
        self.assertTrue(all(not u["count"] for u in result["usage"].values()))
        self.assertTrue(all(v["status"]=="disabled" for v in result["coverage"].values()))
        self.assertFalse(json.loads(self.c.file.read_text())["settings"]["activity"])

    def test_corrupt_preferences_are_preserved(self):
        self.c.data.mkdir()
        self.c.file.write_text("broken")
        clone = Catalog(self.c.home,self.c.data,demo=True)
        self.assertTrue(clone.snapshot()["readOnly"])
        self.assertTrue(clone.snapshot()["warnings"])
        with self.assertRaises(ValueError):
            clone.request("settings",{"plugins":True})
        self.assertEqual(self.c.file.read_text(),"broken")

    def test_two_instances_require_rescan_before_overwriting(self):
        other = Catalog(self.c.home, self.c.data, demo=True)
        ident = self.prd["id"]
        other.snapshot()
        self.request("annotate", id=ident, value={"favorite": True})
        with self.assertRaisesRegex(ValueError, "重新扫描"):
            other.request("annotate", {"id": ident, "value": {"note": "notes"}})
        other.request("refresh", {})
        result = other.request("annotate", {"id": ident, "value": {"note": "notes"}})
        self.assertTrue(result["annotations"][ident]["favorite"])
        self.assertEqual(result["annotations"][ident]["note"], "notes")

    def test_malformed_nested_preferences_are_read_only(self):
        self.c.data.mkdir()
        self.c.file.write_text(json.dumps({"settings": {}, "annotations": {}, "scenes": ["corrupt"]}))
        other = Catalog(self.c.home, self.c.data, demo=True)
        self.assertTrue(other.snapshot()["readOnly"])
        self.assertFalse(other.snapshot()["scenes"])

    def test_read_only_and_unavailable_backup(self):
        copy = Catalog(self.c.home,self.c.data,demo=True,read_only=True)
        result = copy.snapshot()
        with self.assertRaises(ValueError):
            copy.request("preview",{"changes":[self.change],"revision":result["revision"]})
        self.assertIn("body",copy.request("detail",{"id":self.prd["id"]}))
        with patch.object(copy.board,"history",side_effect=ValueError()):
            incomplete = copy.snapshot()
            self.assertTrue(incomplete["historyError"])
            self.assertTrue(incomplete["items"])

    def test_no_secrets_in_metadata_or_raw(self):
        p = self.c.home/".agents/skills/test-redact/SKILL.md"
        p.parent.mkdir()
        token = "sk-"+"abc012"*6
        p.write_text(f"---\nname: test-redact\ndescription: Secret example {token}\n---\n{token}")
        result = self.request("refresh")
        self.assertNotIn(token,json.dumps(result))
        x = next(x for x in result["items"] if x["name"]=="test-redact")
        self.assertNotIn(token,self.request("detail",id=x["id"])["body"])
