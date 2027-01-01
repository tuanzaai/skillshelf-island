"""Optional integration tests with installed clients and an isolated personal directory.

No model messages, real projects, real settings or user credentials are supplied.
Run with python3 -B -m unittest -v tests.client_smoke
"""
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import threading
import unittest

from skilldesk.demo import create_demo


def locate(command):
    candidates = [shutil.which(command), Path.home() / ".local/bin" / command]
    if command == "codex":
        candidates.append(Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/"
                               "CodexCLI.app/Contents/MacOS/codex"))
    return next((str(path) for path in candidates if path and os.access(path, os.X_OK)), None)


class ClientSmoke(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = create_demo(Path(tmp.name))
        home = self.db.home
        self.cwd = home / "Testcase"
        self.cwd.mkdir()
        self.env = {
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": str(home), "CODEX_HOME": str(home / ".codex"),
            "CLAUDE_CONFIG_DIR": str(home / ".claude"), "GEMINI_CLI_HOME": str(home),
            "GEMINI_CLI_NO_UPDATE_NOTIFIER": "1", "GEMINI_TELEMETRY_ENABLED": "false",
            "TERM": "dumb", "CI": "1", "NO_COLOR": "1", "LANG": "en_US.UTF-8",
            "TMPDIR": str(Path(tmp.name)) + "/", "DO_NOT_TRACK": "1",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1",
            "ANTHROPIC_BASE_URL": "http://127.0.0.1:1",
            "HTTP_PROXY": "http://127.0.0.1:1", "HTTPS_PROXY": "http://127.0.0.1:1",
        }
        self.lib = self.db.snapshot()
        self.skill = next(i for i in self.lib["items"] if i["name"] == "product-prd")

    def control(self, args, messages):
        """Send initialization and listing messages only, with a bounded wait."""
        process = subprocess.Popen(args, cwd=self.cwd, env=self.env, text=True,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, bufsize=1)
        replies = queue.Queue()

        def reader():
            for line in process.stdout:
                replies.put(line)
            replies.put(None)

        worker = threading.Thread(target=reader, daemon=True)
        worker.start()
        try:
            for message, expected in messages:
                process.stdin.write(json.dumps(message) + "\n")
                process.stdin.flush()
                if expected:
                    for _ in range(50):
                        line = replies.get(timeout=12)
                        if line is None:
                            self.fail("Client terminated before the list was returned")
                        response = json.loads(line)
                        if expected(response):
                            break
                    else:
                        self.fail("No matching list response")
            return response
        finally:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            worker.join(timeout=1)
            process.stdin.close()
            process.stdout.close()

    def codex(self, binary):
        reply = self.control([binary, "app-server"], [
            ({"method": "initialize", "id": 1, "params": {
                "clientInfo": {"name": "skillshelf-local-test", "version": "1.0.0"}}},
             lambda d: d.get("id") == 1),
            ({"method": "initialized", "params": {}}, None),
            ({"method": "skills/list", "id": 2, "params": {
                "cwds": [str(self.cwd)], "forceReload": True}}, lambda d: d.get("id") == 2),
        ])
        skills = reply["result"]["data"][0]["skills"]
        return {i["name"]: i["enabled"] for i in skills}

    def gemini(self, binary):
        text = subprocess.check_output([binary, "skills", "list", "--all"], env=self.env,
                                       cwd=self.cwd, timeout=18, text=True, stderr=subprocess.DEVNULL)
        return {name: value == "Enabled" for name, value in
                re.findall(r"([\w-]+)\s+\[(Enabled|Disabled)\]", text)}

    def claude(self, binary):
        args = [binary, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
                "--verbose", "--strict-mcp-config", "--no-session-persistence", "--setting-sources", "user"]
        init = {"type":"control_request", "request_id":"skillshelf-local", "request":{"subtype":"initialize"}}
        reply = self.control(args, [(init, lambda d:d.get("type") == "control_response")])
        commands = reply["response"]["response"]["commands"]
        return {item["name"]:True for item in commands}

    def check_client(self, agent):
        binary = locate(agent)
        if not binary:
            self.skipTest(agent+" is not installed")
        inspect = getattr(self, agent)
        path = self.db.board.paths[agent]
        initial = path.read_bytes()
        before = inspect(binary)
        self.assertTrue(before["product-prd"])
        self.assertTrue(before["model-eval"])
        changes = [{"agent":agent, "id":self.skill["id"], "state":"off"}]
        plan = self.db.request("preview", {"revision":self.lib["revision"], "changes":changes})
        applied = self.db.request("apply", {"revision":self.lib["revision"],
                                             "confirm":True, "token":plan["token"]})
        after = inspect(binary)
        if agent == "claude":
            self.assertNotIn("product-prd", after)
        else:
            self.assertFalse(after["product-prd"])
        self.assertTrue(after["model-eval"])
        self.db.request("undo", {"revision":applied["revision"], "confirm":True,
                                 "id":applied["history"][0]["id"]})
        self.assertEqual(initial, path.read_bytes())
        restored = inspect(binary)
        self.assertTrue(restored["product-prd"])
        self.assertTrue(restored["model-eval"])

    def test_codex(self):
        self.check_client("codex")

    def test_gemini(self):
        self.check_client("gemini")

    def test_claude(self):
        self.check_client("claude")


if __name__ == "__main__":
    unittest.main()
