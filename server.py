#!/usr/bin/env python3
"""SkillShelf local web UI. No remote listening, remote assets or telemetry."""
import argparse
import errno
import gzip
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
from urllib.parse import urlsplit
import webbrowser

from skilldesk import __version__
from skilldesk.catalog import Catalog
from skilldesk.demo import create_demo

HERE = Path(__file__).resolve().parent
WEB = HERE / "web"
DEFAULT_PORT = 47321
HOST = "127.0.0.1"
STATIC = {
    "lifecycle.js": "text/javascript",
    "maintenance.js": "text/javascript", "maintenance.css": "text/css",
    "evaluation.js": "text/javascript", "evaluation.css": "text/css",
    "health.js": "text/javascript", "health.css": "text/css",
    "island.css": "text/css", "island.js": "text/javascript", "transport.js": "text/javascript",
    "app.js": "text/javascript", "library.js": "text/javascript", "ui.js": "text/javascript",
    "views.js": "text/javascript", "panels.js": "text/javascript",
    "base.css": "text/css", "pages.css": "text/css", "panels.css": "text/css",
    "icons.svg": "image/svg+xml", "mark.svg": "image/svg+xml",
    "LICENSE-lucide.txt": "text/plain",
}
LIMIT = 2 * 1024 * 1024


def instance_id(demo, ro):
    return hashlib.sha256(f"{HERE}:{__version__}:{demo}:{ro}".encode()).hexdigest()[:20]


class Service(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, port, live, demo):
        self.catalogs = {"sample": demo}
        if live is not None:
            self.catalogs["live"] = live
        self.tokens = {k: secrets.token_urlsafe(32) for k in self.catalogs}
        self.instance = instance_id(live is None, demo.read_only)
        super().__init__((HOST, port), Request)
        self.host = f"{HOST}:{self.server_port}"
        self.origin = "http://" + self.host
        self.url = self.origin + ("/" if live else "/demo")

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(15)
        return sock, addr


class Request(BaseHTTPRequestHandler):
    server_version = "SkillShelf"
    sys_version = ""

    def log_message(self, fmt, *args):
        # Do not put local paths or skill names in the console.
        pass

    def _send(self, code, body, media="application/json"):
        use_gzip = len(body) > 16384 and "gzip" in self.headers.get("Accept-Encoding", "")
        if use_gzip:
            body = gzip.compress(body, compresslevel=2)
        try:
            self.send_response(code)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", media + "; charset=utf-8")
            self.send_header("Content-Security-Policy",
                "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Referrer-Policy", "no-referrer")
            if use_gzip:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def _json(self, code, value):
        self._send(code, json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace"))

    def _blocked(self):
        if self.headers.get_all("Host") != [self.server.host]:
            return True
        origin = self.headers.get("Origin")
        return origin is not None and origin != self.server.origin

    def do_GET(self):
        if self._blocked():
            return self._json(403, {"error": "只允许本机访问。"})
        path = urlsplit(self.path).path
        if path == "/health":
            return self._json(200, {"app": "SkillShelf", "id": self.server.instance})
        if path in {"/", "/demo", "/index.html", "/island", "/demo/island"}:
            scope = "sample" if path.startswith("/demo") or "live" not in self.server.catalogs else "live"
            page = "island.html" if path.endswith("/island") else "index.html"
            html = ((WEB / page).read_text("utf-8")
                    .replace("@SESSION@", self.server.tokens[scope])
                    .replace("@SCOPE@", scope)
                    .replace("@LIVE@", "1" if "live" in self.server.catalogs else "0")
                    .replace("@VERSION@", __version__))
            return self._send(200, html.encode("utf-8"), "text/html")
        key = path[1:]
        if key in STATIC and (WEB / key).is_file():
            return self._send(200, (WEB / key).read_bytes(), STATIC[key])
        return self._json(404, {"error": "找不到页面。"})

    def do_POST(self):
        parts = self.path.split("/")
        if len(parts) != 4 or parts[1] != "api" or parts[2] not in self.server.catalogs:
            return self._json(404, {"error": "未知操作。"})
        scope, action = parts[2:]
        token = self.headers.get("X-SkillShelf", "")
        if (self._blocked() or self.headers.get("Origin") != self.server.origin or
                not token.isascii() or not secrets.compare_digest(token, self.server.tokens[scope])):
            return self._json(403, {"error": "会话已更换，请重新载入页面。"})
        if self.headers.get_content_type() != "application/json" or "Transfer-Encoding" in self.headers:
            return self._json(415, {"error": "仅支持 JSON 请求。"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 1 <= size <= LIMIT:
                return self._json(413, {"error": "请求过大或为空。"})
            data = json.loads(self.rfile.read(size))
        except (OSError, ValueError, RecursionError):
            return self._json(400, {"error": "请求格式不正确。"})
        try:
            result = self.server.catalogs[scope].request(action, data)
            self._json(200, result)
        except (UnicodeError, OSError, subprocess.SubprocessError):
            self._json(409, {"error": "本地文件或应用暂时无法访问。请检查权限后重新扫描。"})
        except ValueError as e:
            self._json(409, {"error": str(e)[:320]})
        except Exception as e:
            print("内部错误", type(e).__name__, file=sys.stderr)
            self._json(500, {"error": "操作未完成，请重新扫描以核对当前状态。"})


def open_url(url):
    if sys.platform == "darwin":
        for name in ("Aside", "Safari"):
            if (Path("/Applications") / (name + ".app")).is_dir():
                if subprocess.run(["/usr/bin/open", "-a", name, url], check=False).returncode == 0:
                    return
        return
    webbrowser.open(url)


def already_running(port, expected):
    connection = http.client.HTTPConnection(HOST, port, timeout=1)
    try:
        connection.request("GET", "/health")
        reply = connection.getresponse()
        return reply.status == 200 and json.loads(reply.read(1024)) == {"app": "SkillShelf", "id": expected}
    except (OSError, http.client.HTTPException, ValueError):
        return False
    finally:
        connection.close()


def watch_parent(server):
    """The Mac wrapper owns this process. Exit if it is closed or force-quit."""
    parent = os.getppid()
    def check():
        while parent != 1 and os.getppid() == parent:
            threading.Event().wait(2)
        server.shutdown()
    threading.Thread(target=check, daemon=True).start()


def main():
    args = argparse.ArgumentParser(description="SkillShelf · 本地技能管理器")
    args.add_argument("--demo", action="store_true", help="仅提供隔离演示")
    args.add_argument("--read-only", action="store_true", help="仅允许浏览和扫描")
    args.add_argument("--open", action="store_true", help="打开浏览器")
    args.add_argument("--desktop", action="store_true", help=argparse.SUPPRESS)
    args.add_argument("--port", type=int, default=DEFAULT_PORT, help="本机端口，0 为自动选择")
    options = args.parse_args()
    if not 0 <= options.port <= 65535:
        args.error("端口应在 0 到 65535 之间")
    identity = instance_id(options.demo, options.read_only)
    if not options.desktop and options.port and already_running(options.port, identity):
        url = f"http://{HOST}:{options.port}/" + ("demo" if options.demo else "")
        print("SkillShelf 已经在运行", url)
        if options.open:
            open_url(url)
        return
    with tempfile.TemporaryDirectory(prefix="skillshelf-") as tmp:
        demo = create_demo(Path(tmp), options.read_only)
        home = Path.home()
        data = home / "Library/Application Support/SkillShelf"
        live = None if options.demo else Catalog(home, data, read_only=options.read_only)
        try:
            server = Service(options.port, live, demo)
        except OSError as e:
            if e.errno != errno.EADDRINUSE:
                raise
            server = Service(0, live, demo)
        with server:
            signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
            if options.desktop:
                watch_parent(server)
                print(server.url, flush=True)
            else:
                print(f"SkillShelf {__version__}   {server.url}\n保留此窗口以继续访问。按 Ctrl+C 停止服务。", flush=True)
            if options.open:
                threading.Thread(target=open_url, args=(server.url,), daemon=True).start()
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print("\nSkillShelf 已停止。")
            finally:
                for catalog in server.catalogs.values():
                    if catalog.evaluations:
                        catalog.evaluations.close()


if __name__ == "__main__":
    main()
