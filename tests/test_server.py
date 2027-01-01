"""Exercise the HTTP handler with in-memory requests. No socket or account needed."""
from io import BytesIO
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from server import Request, LIMIT, STATIC
from skilldesk.demo import create_demo


class Connection:
    def __init__(self, raw):
        self.raw = BytesIO(raw)
        self.sent = BytesIO()

    def makefile(self, *_):
        return self.raw

    def sendall(self, data):
        self.sent.write(data)


class ServerTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.host = "127.0.0.1:47321"
        self.origin = "http://" + self.host
        self.server = SimpleNamespace(
            host=self.host, origin=self.origin, instance="unit-test",
            catalogs={"sample": create_demo(home / "a"), "live": create_demo(home / "b")},
            tokens={"sample": "sample-only", "live": "live-only"},
        )

    def call(self, path, method="GET", data=None, **headers):
        body = json.dumps(data or {}).encode()
        values = {"Host": self.host}
        if method == "POST":
            values.update({"Content-Length": str(len(body)), "Content-Type": "application/json",
                           "Origin": self.origin, "X-SkillShelf": "sample-only"})
        values.update(headers)
        head = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k,v in values.items()) + "\r\n"
        conn=Connection(head.encode()+body)
        Request(conn,("127.0.0.1",51115),self.server)
        status, response = conn.sent.getvalue().split(b"\r\n\r\n",1)
        return int(status.split(b" ")[1]), status.decode(), response.decode()

    def test_frontend_files_and_headers(self):
        for key in ("", "demo", "island", "demo/island", *STATIC):
            status, hdr, content = self.call("/"+key)
            self.assertEqual(status,200,key)
            self.assertIn("Cache-Control: no-store",hdr)
            self.assertIn("frame-ancestors 'none'",hdr)
            self.assertNotIn("Access-Control-Allow-Origin",hdr)
            self.assertTrue(content)
        live, demo = self.call("/")[2], self.call("/demo")[2]
        self.assertIn("live-only",live)
        self.assertNotIn("sample-only",live)
        self.assertIn("sample-only",demo)
        self.assertNotIn("live-only",demo)
        self.assertNotIn("@SESSION@",demo)

    def test_island_routes_cannot_cross_sample_and_real(self):
        for path,scope,blocked in (("/island","live","sample"),("/demo/island","sample","live")):
            page=self.call(path)[2]
            self.assertIn('data-scope="'+scope+'"',page)
            self.assertIn('src="/island.js"',page)
            self.assertIn(scope+"-only",page)
            self.assertNotIn(blocked+"-only",page)
            for action in ("verify","temporary-start","apply","undo","lifecycle","annotate",
                           "eval-connect","eval-options","eval-preview","eval-inputs","eval-cancel",
                           "eval-resume-preview","eval-start","eval-stop","eval-review","eval-history","eval-report","eval-remove",
                           "eval-copy-advice","eval-copy-list","eval-copy-create","eval-copy-save","eval-copy-open",
                           "eval-pair-preview","eval-proposal-preview","eval-copy-file-preview","eval-copy-file-confirm",
                           "eval-copy-pin","eval-copy-remove","eval-copy-file-cancel"):
                self.assertEqual(self.call(f"/api/{scope}/{action}","POST",
                    **{"X-SkillShelf":blocked+"-only"})[0],403)
        del self.server.catalogs["live"]
        for path in ("/island","/demo/island"):
            page=self.call(path)[2]
            self.assertIn('data-scope="sample"',page)
            self.assertIn('data-live="0"',page)
            self.assertNotIn("live-only",page)

    def test_catalog_and_demo_never_share_tokens(self):
        status,_,response = self.call("/api/sample/library","POST")
        self.assertEqual(status,200)
        self.assertTrue(json.loads(response)["items"])
        self.assertEqual(self.call("/api/live/library","POST")[0],403)
        self.assertEqual(self.call("/api/sample/library","POST",**{"X-SkillShelf":"live-only"})[0],403)
        del self.server.catalogs["live"]
        self.assertIn("sample-only",self.call("/")[2])
        self.assertEqual(self.call("/api/live/library","POST",**{"X-SkillShelf":"live-only"})[0],404)

    def test_both_pages_load_only_registered_frontend_modules(self):
        for name in ("", "island", *[key for key in STATIC if key.endswith(".js")]):
            source = self.call("/"+name)[2]
            links = (re.findall(r'(?:src|href)="/([\w.-]+)"', source)
                     if name in ("", "island") else
                     re.findall(r"""(?:from\s*|import\s*(?:\(\s*)?)['"]\./([\w.-]+)['"]""", source))
            for key in links:
                self.assertIn(key, STATIC, f"{name} requests unregistered module {key}")

    def test_host_origin_and_request_limits(self):
        self.assertEqual(self.call("/", Host="untrusted.invalid")[0],403)
        for key,value,status in [
            ("Origin","https://untrusted.invalid",403),("Origin","null",403),("X-SkillShelf","",403),
            ("Content-Type","text/plain",415), ("Transfer-Encoding","chunked",415),
            ("Content-Length",str(LIMIT+1),413),("Content-Length","-1",413),
            ("Content-Length","bad",400),("Content-Length","1",400),
        ]:
            with self.subTest(key=key,value=value):
                self.assertEqual(self.call("/api/sample/refresh","POST",**{key:value})[0],status)

    def test_no_unlisted_files_or_arbitrary_reads(self):
        for path in ["/.git/config", "/../server.py", "/%2e%2e/server.py",
                     "/home", "/api/sample/library", "/skilldesk/catalog.py","/etc/passwd"]:
            self.assertEqual(self.call(path)[0],404)
        status,_,response = self.call("/api/sample/detail","POST",{"id":"../../server.py"})
        self.assertEqual(status,409)
        self.assertNotIn("Traceback",response)
        self.assertTrue(json.loads(response)["error"])

    def test_local_preferences_do_not_cross_libraries(self):
        status,_,raw=self.call("/api/sample/library","POST")
        ident=json.loads(raw)["items"][0]["id"]
        status,_,raw=self.call("/api/sample/annotate","POST",{"id":ident,"value":{"favorite":True}})
        self.assertEqual(status,200)
        self.assertTrue(json.loads(raw)["annotations"][ident]["favorite"])
        self.assertFalse(self.server.catalogs["live"].file.exists())
