"""Real backend actions in a disposable home, never the user's settings."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from skilldesk.catalog import Catalog
from skilldesk.demo import create_demo
from skilldesk.verify import compare


class IslandTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = create_demo(Path(tmp.name))
        self.snap = self.db.snapshot()
        self.ids = {x["name"]: x["id"] for x in self.snap["items"] if x["scope"] == "user"}
        self.config = self.db.home / ".codex/config.toml"

    def send(self, method, **kwargs):
        return self.db.request(method, dict(revision=self.snap["revision"], **kwargs))

    def commit(self, preview):
        self.snap = self.send("apply", token=preview["token"], confirm=True)

    def switch(self, *names, value="off", agent="codex"):
        self.commit(self.send("preview",changes=[
            dict(id=self.ids[name],agent=agent,state=value) for name in names]))

    def start(self, agent="codex", name="lark-doc"):
        self.commit(self.send("temporary-start",agent=agent,id=self.ids[name]))

    def finish(self, agent="codex"):
        self.commit(self.send("temporary-end",agent=agent,id=self.snap["temporary"][agent]["id"]))

    def state(self, name, agent="codex"):
        return self.snap["states"][self.ids[name]][agent]["state"]

    def test_temporary_dependency_roundtrip_all_clients(self):
        for agent in ("codex","claude","gemini"):
            with self.subTest(agent=agent):
                names = ("lark-doc",) if agent == "claude" else ("lark-doc","lark-shared")
                if agent == "claude":
                    # Missing dependency in Claude must not leak over from Codex.
                    self.switch("lark-doc",agent=agent)
                    with self.assertRaisesRegex(ValueError,"缺失"):
                        self.start(agent)
                    names = ("model-eval",)
                self.switch(*names,agent=agent)
                previous=self.db.board.paths[agent].read_bytes()
                self.start(agent,names[0])
                self.assertTrue(all(self.state(n,agent)=="on" for n in names))
                self.finish(agent)
                self.assertNotIn(agent,self.snap["temporary"])
                self.assertEqual(previous,self.db.board.paths[agent].read_bytes())

    def test_keep_previous_dependency_and_other_edit_after_restart(self):
        self.switch("lark-doc", "ai-headline-guide")
        self.start()
        self.assertEqual(sum(m["added"] for m in self.snap["temporary"]["codex"]["members"]),1)
        self.db=Catalog(self.db.home,self.db.data,demo=True)
        self.snap=self.db.snapshot()
        self.switch("ai-headline-guide",value="on")
        self.config.write_text(self.config.read_text()+"\n# another edit\n")
        self.finish()
        self.assertIn("# another edit",self.config.read_text())
        self.assertEqual(self.state("ai-headline-guide"),"on")
        self.assertEqual(self.state("lark-shared"),"on")
        self.assertEqual(self.state("lark-doc"),"off")

    def test_no_disable_or_second_session_during_active_use(self):
        self.switch("lark-doc","lark-shared","model-eval")
        self.start()
        with self.assertRaisesRegex(ValueError,"临时"):
            self.switch("lark-shared")
        with self.assertRaisesRegex(ValueError,"临时"):
            self.start(name="model-eval")
        self.finish()
        self.assertEqual(self.state("lark-shared"),"off")

    def test_end_is_reversible(self):
        self.switch("lark-doc","lark-shared")
        self.start()
        start=self.snap["temporary"]["codex"]["id"]
        self.finish()
        self.snap=self.send("undo",id=self.snap["history"][0]["id"],confirm=True)
        self.assertEqual(self.snap["temporary"]["codex"]["id"],start)
        self.snap=self.send("undo",id=start,confirm=True)
        self.assertFalse(self.snap["temporary"])
        self.assertEqual(self.state("lark-doc"),"off")

    def test_restore_does_not_break_new_dependants(self):
        self.switch("lark-doc", "lark-shared","lark-sheets")
        self.start()
        other=self.db.home / ".agents/skills/lark-sheets/SKILL.md"
        other.write_text(other.read_text().replace("metadata:\n",
            'metadata:\n  requires:\n    skills: ["lark-shared"]\n'))
        self.snap=self.send("refresh")
        self.switch("lark-sheets",value="on")
        raw=self.config.read_bytes()
        with self.assertRaisesRegex(ValueError,"仍在使用的依赖"):
            self.finish()
        self.assertEqual(self.config.read_bytes(),raw)
        self.switch("lark-sheets")
        self.finish()
        self.assertEqual(self.state("lark-shared"),"off")

    def test_concurrent_clients_never_restore_each_other(self):
        for agent in ("gemini","codex"):
            self.switch("lark-doc","lark-shared",agent=agent)
            self.start(agent)
        before=self.db.board.paths["gemini"].read_bytes()
        self.finish("codex")
        self.assertEqual(self.db.board.paths["gemini"].read_bytes(),before)
        self.assertEqual(set(self.snap["temporary"]),{"gemini"})
        self.finish("gemini")
        self.assertFalse(self.snap["temporary"])

    def test_external_change_does_not_overwrite(self):
        self.switch("lark-doc","lark-shared")
        self.start()
        raw=self.config.read_text().replace("enabled = true","enabled = false")
        self.config.write_text(raw)
        self.snap=self.send("sync")
        with self.assertRaisesRegex(ValueError,"临时入口已变化"):
            self.finish()
        key=self.snap["temporary"]["codex"]["id"]
        with self.assertRaises(ValueError):
            self.send("temporary-keep",agent="codex",id=key)
        self.snap=self.send("temporary-keep",agent="codex",id=key,confirm=True)
        self.assertEqual(self.config.read_text(),raw)
        self.assertFalse(self.snap["temporary"])

    def test_changed_skill_must_not_be_restored(self):
        self.switch("lark-doc")
        self.start()
        target=self.db.home/".agents/skills/lark-doc/SKILL.md"
        target.write_text(target.read_text()+"new revision")
        self.snap=self.send("refresh")
        with self.assertRaisesRegex(ValueError,"已变化"):
            self.finish()
        self.assertEqual(self.state("lark-doc"),"on")

    def test_already_on_and_invalid_scope(self):
        with self.assertRaisesRegex(ValueError,"已经启用"):
            self.start()
        with self.assertRaises(ValueError):
            self.send("temporary-start",agent="codex",id="bad")
        with self.assertRaises(ValueError):
            self.send("temporary-end",agent="codex",id="bad")
        with self.assertRaises(ValueError):
            self.send("verify",agent="codex",project="/")
        with self.assertRaises(ValueError):
            self.send("verify",agent="other")

    def test_codex_duplicate_does_not_merge_with_personal(self):
        self.switch("product-prd")
        records=[{"name":"product-prd","enabled":x["scope"]=="project","path":x["path"],
                  "scope":"repo" if x["scope"]=="project" else "user"} for x in self.snap["items"]
                  if x["name"]=="product-prd"]
        result=compare("codex",self.snap,records)
        first=next(i for i in result["items"] if i["name"]=="product-prd")
        self.assertFalse(first["visible"])
        self.assertEqual(first["status"],"other")
        self.assertEqual(first["others"][0]["scope"],"repo")
        self.assertTrue(all(i["status"]=="unknown" for i in result["items"] if i!=first))

    def test_verify_detects_changes_in_flight_and_releases_lock(self):
        def simulate(*_):
            self.switch("product-prd")
            return [],0
        with patch("skilldesk.catalog.client_list",side_effect=simulate):
            with self.assertRaisesRegex(ValueError,"核对期间"):
                self.send("verify",agent="codex")
        with patch("skilldesk.catalog.client_list",return_value=([],0)):
            report=self.send("verify",agent="claude")
            self.assertTrue(all(i["status"]=="unknown" for i in report["items"]))

    def test_read_only_prevents_start(self):
        self.db.read_only=True
        with self.assertRaisesRegex(ValueError,"只读"):
            self.start(name="archive")
