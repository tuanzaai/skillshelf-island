"""Installed Codex ↔ loopback protocol test. No real account, credits or model responses."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from skilldesk.catalog import Catalog
from skilldesk.codex_eval import Codex, READER, _launch
from skilldesk.eval_inputs import TRIAL, PRD_CASES
from skilldesk.verify import locate


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(payload)
        followup = any(x["type"] == "function_call_output" for x in payload["input"])
        wants = any(x.get("name") == READER for x in payload.get("tools", []))
        if wants and not followup:
            item = dict(type="function_call", id="fc_1", call_id="call_1", name=READER,
                        arguments="{}", status="completed")
        else:
            item = dict(type="message", role="assistant", id="msg_1", status="completed",
                        phase="final_answer", content=[{"type": "output_text", "text": "Fixture only."}])
        response = {"id": "resp_" + str(len(self.server.requests)), "object": "response",
                    "model": payload.get("model"), "status": "completed", "output": [item],
                    "usage": {"input_tokens": 9, "output_tokens": 3, "total_tokens": 12}}
        events = [{"type": "response.created", "response": {**response, "status": "in_progress", "output": []}},
                  {"type": "response.output_item.added", "output_index": 0, "item": item},
                  {"type": "response.output_item.done", "output_index": 0, "item": item},
                  {"type": "response.completed", "response": response}]
        wire = "".join("event: " + event["type"] + "\ndata: " + json.dumps(event) + "\n\n" for event in events)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(wire)))
        self.end_headers()
        self.wfile.write(wire.encode())


class FixtureClient(Codex):
    def account(self):
        return "fixture"

    def probe(self):
        return {"account": self.account(), "version": self.version, "windows": [],
                "models": [{"name": "gpt-5.4", "default": True, "effort": "low"}]}

    def call(self, method, params, *args):
        if method != "thread/start":
            return super().call(method, params, *args)
        reply = super().call(method, {**params, "modelProvider": "fixture"}, *args)
        # Only the provider identity differs in this disconnected transport test.
        assert reply["modelProvider"] == reply["thread"]["modelProvider"] == "fixture"
        reply["modelProvider"] = reply["thread"]["modelProvider"] = "openai"
        return reply


@unittest.skipUnless(locate("codex"), "Codex not installed")
class LocalCLI(unittest.TestCase):
    def test_wire_isolation_and_optional_read(self):
        with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as srv:
            srv.requests = []
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            home = Path(folder).resolve()
            cfg = home / ".codex"
            skill = cfg / "skills/fixture"
            skill.mkdir(parents=True)
            (cfg / "AGENTS.md").write_text("WORKSPACE_NOT_SENT")
            (skill / "SKILL.md").write_text("---\nname: fixture\ndescription: NOT_SENT_ALIAS\n---\nPRIVATE_OTHER")
            (cfg / "config.toml").write_text(f"""
model_provider = "fixture"
model = "gpt-5.4"
[model_providers.fixture]
name = "Fixture"
base_url = "http://127.0.0.1:{srv.server_port}/v1"
wire_api = "responses"
requires_openai_auth = false
request_max_retries = 0
stream_max_retries = 0
""")

            def launch(_, work):
                isolation = work / "local"
                (isolation / ".codex").mkdir(parents=True)
                args, env = _launch(isolation, work)
                env.update(CODEX_HOME=str(cfg), NO_PROXY="localhost,127.0.0.1", no_proxy="localhost,127.0.0.1")
                return args, env

            content = "SELECTED_INSTRUCTIONS\n" + "测试段落，仅用于核对长文本的完整性。\n" * 1500 + "END_OF_SKILL"
            plan = {"skill": {"name": "fixture", "description": "OFFER_ONLY"},
                    "material": content, "model": "gpt-5.4", "effort": "low", "account": "fixture"}
            try:
                with patch("skilldesk.codex_eval._launch", launch), FixtureClient(home) as client:
                    for mode, enabled in (("attached", False), ("attached", True), ("optional", True)):
                        record = {}
                        client.run_turn({**plan, "mode": mode}, {"prompt": "SAME_TASK"}, enabled, record)
                        self.assertEqual(record["answer"], "Fixture only.")
                        self.assertEqual(record["loaded"], enabled)
                        self.assertTrue(record["verified"])
                        self.assertEqual(record["usage"]["totalTokens"], 24 if mode == "optional" else 12, mode)
                # A complete six-task batch via the real evaluator and client
                # against the same loopback-only transport. No actual user files.
                with patch("skilldesk.codex_eval._launch", launch), patch("skilldesk.evaluation.Codex", FixtureClient):
                    db = Catalog(home, home / "test-data")
                    db.request("eval-connect", {})
                    snapshot = db.request("eval-preview", {"skillId": TRIAL, "model": plan["model"],
                                                           "mode": "attached", "cases": PRD_CASES})
                    self.assertEqual(len(srv.requests), 4, "previews must not generate any inference traffic")
                    job = db.request("eval-start", {"confirm": True, "token": snapshot["token"]})
                    try:
                        db.evaluations.worker.join(30)
                    finally:
                        db.evaluations.close()
                    result = db.request("eval-report", {"id": job["id"]})
                    self.assertEqual(result["state"], "completed", result.get("error"))
                    self.assertTrue(all(c["comparable"] for c in result["cases"]))
                    responses = [c[k] for c in result["cases"] for k in ("baseline", "withSkill")]
                    self.assertEqual(len({o["thread"] for o in responses}), 6)
                    self.assertTrue(all(o["answer"] == "Fixture only." for o in responses))
                    self.assertEqual(sum(o["usage"]["totalTokens"] for o in responses), 72)
                    # Stop between turns. The second confirmation must generate just one request.
                    class StopAfterFirst(FixtureClient):
                        def run_turn(self, *args):
                            super().run_turn(*args)
                            self.stop.set()
                    preview = db.request("eval-preview", {"skillId": TRIAL, "model": plan["model"],
                                                          "mode": "attached", "cases": [PRD_CASES[0]]})
                    with patch("skilldesk.evaluation.Codex", StopAfterFirst):
                        job = db.request("eval-start", {"confirm": True, "token": preview["token"]})
                        db.evaluations.worker.join(30)
                    first = db.request("eval-report", {"id": job["id"]})
                    self.assertEqual(first["state"], "stopped")
                    db.request("eval-connect", {})
                    preview = db.request("eval-resume-preview", {"id": job["id"]})
                    self.assertEqual(preview["jobs"], [(0, "withSkill")])
                    self.assertEqual(len(srv.requests), 11)
                    db.request("eval-start", {"confirm": True, "token": preview["token"]})
                    db.evaluations.worker.join(30)
                    second = db.request("eval-report", {"id": job["id"]})
                    self.assertEqual(second["state"], "completed")
                    self.assertEqual(first["cases"][0]["baseline"], second["cases"][0]["baseline"])
                    self.assertTrue(second["cases"][0]["comparable"])
                    # Both sides must receive the entry, with only the approved side receiving each attachment.
                    refs = skill / "references"
                    refs.mkdir()
                    (refs / "detail.md").write_text("ORIGINAL_ATTACHMENT")
                    (skill / "SKILL.md").write_text("---\nname: fixture\ndescription: Local test\n---\nTEST_ENTRY")
                    item = next(x for x in db.snapshot()["items"] if x["name"] == "fixture")
                    copy = db.request("eval-copy-create", {"skillId": item["id"], "hash": item["hash"],
                        "cases": [{"prompt": "pair prompt", "rubric": "LOCAL_RUBRIC"}], "files": ["references/detail.md"]})
                    copy = db.request("eval-copy-save", {"id": copy["id"], "revision": copy["revision"],
                        "body": copy["body"]+"\nCANDIDATE_ONLY", "choices": [[]]})
                    paired = db.request("eval-pair-preview", {"id": copy["id"], "revision": copy["revision"],
                        "model": plan["model"], "indexes": [0]})
                    self.assertEqual(len(srv.requests), 12)
                    job = db.request("eval-start", {"token": paired["token"], "confirm": True})
                    db.evaluations.worker.join(30)
                    report = db.request("eval-report", {"id": job["id"]})
                    self.assertEqual(report["state"], "completed", report.get("error"))
                    self.assertTrue(report["cases"][0]["comparable"])
                    self.assertTrue(all(report["cases"][0][side]["loaded"] for side in ("baseline","withSkill")))
            finally:
                srv.shutdown()
            self.assertEqual(len(srv.requests), 14)
            self.assertEqual([len(p.get("tools", [])) for p in srv.requests], [0, 0, 1, 1] + [0]*10)
            serialized = [json.dumps(p) for p in srv.requests]
            for marker in ("WORKSPACE_NOT_SENT", "NOT_SENT_ALIAS", "PRIVATE_OTHER"):
                self.assertFalse(any(marker in p for p in serialized))
            self.assertEqual(["meeting-brief" in p for p in serialized[10:12]], [False, True])
            pair = serialized[-2:]
            self.assertTrue(all("pair prompt" in p and "TEST_ENTRY" in p and "LOCAL_RUBRIC" not in p for p in pair))
            self.assertEqual(["ORIGINAL_ATTACHMENT" in p for p in pair], [True, False])
            self.assertEqual(["CANDIDATE_ONLY" in p for p in pair], [False, True])
            batch = [json.dumps(p, ensure_ascii=False) for p in srv.requests[4:10]]
            self.assertEqual(["meeting-brief" in s for s in batch], [False, True, True, False, False, True])
            for i, case in enumerate(PRD_CASES):
                self.assertTrue(all(case["prompt"] in s for s in batch[2*i:2*i+2]))
                self.assertFalse(any(case["rubric"] in s for s in batch))
            serialized = serialized[:4]
            self.assertEqual(["SELECTED_INSTRUCTIONS" in p for p in serialized], [False, True, False, True])
            self.assertEqual(["END_OF_SKILL" in p for p in serialized], [False, True, False, True])
            for i in (1, 3):
                self.assertTrue(json.dumps(content)[1:-1] in serialized[i],
                                (i, len(content), serialized[i].count(r"\u6d4b\u8bd5\u6bb5\u843d")))
            self.assertTrue(all("SAME_TASK" in p for p in serialized[:3]))
            self.assertNotIn("OFFER_ONLY", serialized[0])
            self.assertIn("OFFER_ONLY", serialized[2])
