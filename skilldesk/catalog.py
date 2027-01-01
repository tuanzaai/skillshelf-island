"""Local product state. The only component allowed to touch agent settings is Switchboard."""
import copy
from datetime import date, datetime, timedelta
import difflib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time

from .insights import analyze
from .dependencies import tool_status, impacts
from .health import diagnose
from .scan import scan, _small_read, _REDACT, compare_resources
from .switches import Switchboard
from .temporary import additions, removals
from .verify import client_list, compare

CONTROLLABLE = ("codex", "claude", "gemini")
MAX_PREVIEW = 240_000
MAX_PREFERENCES = 8 * 1024 * 1024


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def atomic_json(target, value):
    raw = json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8")
    if len(raw) > MAX_PREFERENCES:
        raise ValueError("本地偏好超过 8 MB，请先精简场景和备注。")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.is_symlink() or target.parent.is_symlink():
        raise ValueError("数据目录或文件为软链接，请先检查存储位置。")
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temp:
        try:
            temp.write(raw)
            temp.flush()
            os.fsync(temp.fileno())
            os.replace(temp.name, target)
        finally:
            if os.path.exists(temp.name):
                os.unlink(temp.name)
    return hashlib.sha256(raw).digest()


def _preferences_valid(value):
    if not (isinstance(value, dict) and isinstance(value.get("settings"), dict) and
            isinstance(value.get("annotations"), dict) and isinstance(value.get("scenes"), list) and
            isinstance(value.get("dismissed", []), list)):
        return False
    for entry in value["annotations"].values():
        if not isinstance(entry, dict) or not all(isinstance(v, (str, bool)) for v in entry.values()):
            return False
    for scene in value["scenes"]:
        if (not isinstance(scene, dict) or not isinstance(scene.get("id"), str)
                or not isinstance(scene.get("name"), str) or not isinstance(scene.get("labels"), dict)
                or not isinstance(scene.get("targets"), dict) or not scene["targets"]
                or not isinstance(scene.get("updated"), str)):
            return False
        if not all(a in CONTROLLABLE and isinstance(ids, list) and all(isinstance(i,str) for i in ids)
                   for a, ids in scene["targets"].items()):
            return False
    return all(isinstance(key, str) for key in value.get("dismissed", []))


def _short(value, length=120):
    if not isinstance(value, str) or len(value) > length or "\0" in value:
        raise ValueError("内容过长或格式不正确。")
    return value.strip()


def _flag(value):
    if type(value) is not bool:
        raise ValueError("设置值需要为开或关。")
    return value


def _check_id(value):
    key = _short(value)
    if not key or not all(c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for c in key):
        raise ValueError("条目标识无效，请重新扫描。")
    return key


def _git_dates(file):
    """Untrusted repositories: local history only, no hooks, filters, prompt or network."""
    if not any((d / ".git").exists() for d in file.parents):
        return {}
    env = {"PATH": os.defpath, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""}
    try:
        result = subprocess.run(
            ["git", "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false",
             "-c", "core.hooksPath=/dev/null", "-c", "log.showSignature=false", "log",
             "--no-ext-diff", "--no-textconv", "--format=%aI", "--", file.name],
            cwd=file.parent, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=1.5, check=True)
        dates = result.stdout.decode().splitlines()
        if dates:
            return {"first": dates[-1], "last": dates[0]}
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return {}


class Catalog:
    def __init__(self, home, data_dir, *, demo=False, read_only=False):
        self.home, self.data = Path(home).resolve(), Path(data_dir)
        self.demo, self.read_only = demo, read_only
        self.lock = threading.RLock()
        self.cache = None
        self.evaluations = None
        self.by_id = {}
        self.file = self.data / "library.json"
        self.file_digest = None
        self.forced_read_only = read_only
        self.initial_error = ""
        common = ("orca/workspaces", "orca/projects", "Projects", "Developer")
        projects = [str(self.home / f) for f in common
                    if not demo and (self.home / f).is_dir() and not (self.home / f).is_symlink()
                    and self.home in (self.home / f).resolve().parents]
        self.settings = {"projects": projects, "plugins": True, "market": False, "activity": True}
        self.annotations = {}
        self.scenes = []
        self.dismissed = []
        if self.file.exists():
            try:
                raw = _small_read(self.file, MAX_PREFERENCES)[0]
                self.file_digest = hashlib.sha256(raw).digest()
                local = json.loads(raw)
                if not _preferences_valid(local):
                    raise ValueError()
                self.settings.update(self.validate_settings(local["settings"], existing=True))
                self.annotations, self.scenes = local["annotations"], local["scenes"]
                self.dismissed = local.get("dismissed", [])
            except (ValueError, OSError, RecursionError, TypeError):
                self.initial_error = "本地偏好文件损坏，已暂停写入。请检查 library.json。"
                self.read_only = True
        self.board = Switchboard(self.home, self.data)
        self.pending = None
        self.verifying = threading.Lock()
        self.selected_folder = ""

    def validate_settings(self, values, existing=False):
        if not isinstance(values, dict):
            raise ValueError("设置格式无效。")
        new = dict(self.settings)
        for k in ("plugins", "market", "activity"):
            if k in values:
                new[k] = _flag(values[k])
        if "projects" in values:
            paths = values["projects"]
            if not isinstance(paths, list) or len(paths) > 40:
                raise ValueError("最多添加 40 个项目目录。")
            new["projects"] = []
            for raw in paths:
                value = _short(raw, 2048)
                if not value.startswith(("/", "~/")) or value.startswith("//"):
                    raise ValueError("请填写文件夹的完整路径，例如 ~/Projects。")
                p = self.home / value[2:] if value.startswith("~/") else Path(value)
                try:
                    p = p.resolve(strict=False)
                except (RuntimeError, ValueError, OSError):
                    raise ValueError("目录不存在或无法访问，请检查后重试。")
                if self.home not in p.parents and not (not self.demo and str(p).startswith("/Volumes/") and len(p.parts) >= 4):
                    raise ValueError("请选择个人主目录或已挂载磁盘中的具体项目文件夹。")
                if p == self.home / "Library" or (self.demo and not p.is_relative_to(self.home)):
                    raise ValueError("请选择具体的项目文件夹。")
                if not existing and not p.is_dir() and str(p) not in self.settings["projects"]:
                    raise ValueError("这个路径不是一个可访问的文件夹。")
                if str(p) not in new["projects"]:
                    new["projects"].append(str(p))
        return new

    def _save(self, **changes):
        if self.read_only:
            raise ValueError("当前为只读模式。")
        data = {k: getattr(self, k) for k in ("settings", "annotations", "scenes", "dismissed")}
        data.update(changes)
        self.data.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.data.is_symlink():
            raise ValueError("数据目录不能是链接。")
        fd = os.open(self.data / ".preferences.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            if self._saved_digest() != self.file_digest:
                raise ValueError("另一窗口已更新本地偏好，请重新扫描后重试。")
            self.file_digest = atomic_json(self.file, data)
        finally:
            os.close(fd)
        for key, value in changes.items():
            setattr(self, key, value)

    def _saved_digest(self):
        if not self.file.exists():
            return None
        return hashlib.sha256(_small_read(self.file, MAX_PREFERENCES)[0]).digest()

    def _reload_preferences(self):
        if self._saved_digest() == self.file_digest and not self.initial_error:
            return
        latest = Catalog(self.home, self.data, demo=self.demo, read_only=self.forced_read_only)
        for key in ("settings", "annotations", "scenes", "dismissed", "file_digest", "read_only", "initial_error"):
            setattr(self, key, getattr(latest, key))

    def refresh(self):
        start = time.monotonic()
        s = self.settings
        result = scan(self.home, [Path(p) for p in s["projects"]], s["plugins"], include_market=s["market"])
        items = result["items"]
        states = self.board.states(items)
        tools, self.missing_tools = tool_status(self.home, items, self.demo)
        self.file_findings = {i["id"]: i.pop("diagnostics") for i in items if "diagnostics" in i}
        health = diagnose(items, states, self.file_findings, self.missing_tools)
        analysis = analyze(self.home, items, states, include_activity=s["activity"])
        warnings = result["warnings"] + analysis.pop("warnings", [])
        if self.initial_error:
            warnings.insert(0, self.initial_error)
        self.cache = {**result, **analysis, "states": states, "warnings": warnings,
                      "tools": tools, "health": health,
                      "scannedAt": now(), "elapsed": round(time.monotonic() - start, 2),
                      "revision": secrets.token_urlsafe(14)}
        self.by_id = {i["id"]: i for i in items}
        self.pending = None

    def _meta(self):
        history_error = ""
        try:
            history = self.board.history()
            temporary = self.board.temporary()
        except (OSError, ValueError):
            history, temporary = [], {}
            history_error = "无法安全读取本地备份。请检查备份目录和权限后重新扫描。"
        return {"settings": self.settings, "annotations": self.annotations, "scenes": self.scenes,
                "dismissed": self.dismissed, "history": history, "historyError": history_error,
                "temporary": temporary,
                "demo": self.demo, "readOnly": self.read_only, "home": str(self.home),
                "dataDir": str(self.data), "native": sys.platform == "darwin" and not self.demo}

    def snapshot(self):
        if self.cache is None:
            self.refresh()
        return {**self.cache, **self._meta()}

    def _sync(self, committed=False):
        """Reread switches on open without rescanning every project or history DB."""
        previous = self.settings
        self._reload_preferences()
        if not self.cache or self.settings != previous:
            self.refresh()
        else:
            states = self.board.states(self.cache["items"])
            if committed or states != self.cache["states"]:
                health = diagnose(self.cache["items"], states, self.file_findings, self.missing_tools)
                self.cache = {**self.cache, "revision": secrets.token_urlsafe(14),
                              "states": states, "health": health}
                self.pending = None
        return self.snapshot()

    def _item(self, ident):
        item = self.by_id.get(_check_id(ident))
        if not item:
            raise ValueError("找不到该条目，请重新扫描。")
        return item

    def _check_file(self, item):
        p = Path(item["path"])
        if p.is_symlink() or p.resolve() != p or not p.is_file():
            raise ValueError("文件已移动，或链接目标已改变，请先重新扫描。")
        return p

    def _read(self, item):
        p = self._check_file(item)
        raw, _ = _small_read(p, 2*1024*1024)
        if hashlib.sha256(raw).hexdigest() != item["hash"]:
            raise ValueError("文件在扫描后有变化，请重新扫描再查看。")
        return _REDACT.sub("•••", raw.decode("utf-8-sig"))

    def _compare(self, data):
        a, b = [self._item(data.get(key)) for key in ("a", "b")]
        left, right = self._read(a), self._read(b)
        # Bound quadratic diff work on large third-party manuals.
        if max(len(left), len(right)) > MAX_PREVIEW or max(left.count("\n"), right.count("\n")) > 4500:
            raise ValueError("文件过大，请在文件夹中对照查看。")
        diff = difflib.unified_diff(left.splitlines(), right.splitlines(),
                                    fromfile="A  " + a["name"], tofile="B  " + b["name"], n=2, lineterm="")
        lines = []
        for line in diff:
            if len(lines) == 700:
                break
            lines.append(line)
        return {"lines": lines, "truncated": len(lines) == 700, "same": a["hash"] == b["hash"],
                "resources": compare_resources(a, b)}

    def _annotate(self, data):
        key = self._item(data.get("id"))["id"]
        patch = data.get("value")
        if not isinstance(patch, dict):
            raise ValueError("填写信息的格式无效。")
        previous = dict(self.annotations.get(key, {}))
        if "later" in patch:
            if _flag(patch["later"]):
                previous["laterUntil"] = (date.today() + timedelta(days=7)).isoformat()
            else:
                previous.pop("laterUntil", None)
        if "undoIntent" in patch:
            if (patch["undoIntent"] is not True or "intent" in patch
                    or "previousIntent" not in previous):
                raise ValueError("没有可以撤销的使用计划，请刷新清单。")
            previous["intent"] = previous.pop("previousIntent")
        if "intent" in patch:
            intent = _short(patch["intent"])
            if intent != previous.get("intent", ""):
                if _flag(patch.get("rememberIntent", False)):
                    previous["previousIntent"] = previous.get("intent", "")
                else:
                    previous.pop("previousIntent", None)
            previous["intent"] = intent
        for field in ("alias", "purpose", "origin", "started", "note", "tags"):
            if field in patch:
                previous[field] = _short(patch[field], 1000 if field == "note" else 160)
        if "favorite" in patch:
            previous["favorite"] = _flag(patch["favorite"])
        if previous.get("intent", "") not in ("", "regular", "reserve", "archive"):
            raise ValueError("未识别的使用计划。")
        if previous.get("started"):
            try:
                if date.fromisoformat(previous["started"]) > date.today():
                    raise ValueError()
            except ValueError:
                raise ValueError("请填写有效的开发日期，不能晚于今天。")
        self._save(annotations={**self.annotations, key: previous})
        return self._meta()

    def _scene(self, data):
        """A saved scene is explicit per platform and never applies on save."""
        ident = data.get("id")
        old = next((s for s in self.scenes if s["id"] == ident), None)
        if ident and not old:
            raise ValueError("找不到该场景。")
        remaining = [s for s in self.scenes if s["id"] != ident]
        if data.get("delete") is True and old:
            self._save(scenes=remaining)
            return self._meta()
        name = _short(data.get("name"), 32)
        if not name or any(s["name"] == name for s in remaining):
            raise ValueError("场景名称不能为空或重复。")
        agents = data.get("targets")
        if not isinstance(agents, dict) or not agents:
            raise ValueError("请选择需要管理的平台。")
        targets = {}
        for agent, chosen in agents.items():
            if agent not in CONTROLLABLE or not isinstance(chosen, list):
                raise ValueError("不支持的平台或场景。")
            target = []
            for key in chosen:
                item = self._item(key)
                if item["scope"] != "user" or item["kind"] != "skill" or not self.cache["states"].get(key,{}).get(agent,{}).get("writable"):
                    raise ValueError("有条目不属于此平台的可管理技能，请刷新后重试。")
                if key not in target:
                    target.append(key)
            targets[agent] = target
        if not any(targets.values()):
            raise ValueError("场景至少需要一个启用的技能。")
        entry = {"id": ident or secrets.token_hex(10), "name": name, "targets": targets,
                 "labels": {k: self.by_id[k]["name"] for keys in targets.values() for k in keys},
                 "updated": now()}
        self._save(scenes=[entry] + remaining)
        return self._meta()

    def _changes(self, data):
        changes = data.get("changes")
        if not isinstance(changes, list) or not 1 <= len(changes) <= 4000:
            raise ValueError("请选择要修改的技能。")
        clean, seen = [], set()
        for c in changes:
            if not isinstance(c, dict):
                raise ValueError("开关格式错误。")
            ident = self._item(c.get("id"))["id"]
            agent, state = c.get("agent"), c.get("state")
            if agent not in CONTROLLABLE or (ident, agent) in seen:
                raise ValueError("重复或未知的平台操作。")
            meta = self.cache["states"].get(ident, {}).get(agent, {})
            if not meta.get("writable") or state not in meta.get("options", []):
                raise ValueError("条目不可写或不支持此状态，请重新扫描。")
            if state != meta["state"]:
                clean.append({"id": ident, "agent": agent, "state": state})
            seen.add((ident, agent))
        if not clean:
            raise ValueError("当前状态已经匹配，无需写入。")
        return clean

    def _dispatch(self, action, data):
        if action == "sync":
            return self._sync()
        if action == "refresh":
            self._reload_preferences()
            self.refresh()
        if action in ("library", "refresh"):
            return self.snapshot()
        if self.cache is None:
            self.refresh()
        if action == "lifecycle":
            from .lifecycle import overview
            return overview(self)
        if action == "detail":
            item = self._item(data.get("id"))
            p = self._check_file(item)
            body = self._read(item)
            return {"body": body[:MAX_PREVIEW], "truncated": len(body) > MAX_PREVIEW,
                    "git": _git_dates(p) if item["scope"] in {"source","project","user"} else {}}
        if action == "compare":
            return self._compare(data)
        if action == "reveal" and sys.platform == "darwin" and not self.demo:
            p = self._check_file(self._item(data.get("id")))
            subprocess.Popen(["/usr/bin/open", "-R", str(p)], close_fds=True)
            return {"ok": True}
        if action == "choose-folder" and sys.platform == "darwin" and not self.demo:
            result = subprocess.run(["/usr/bin/osascript", "-e",
                'POSIX path of (choose folder with prompt "选择含 Skill 或规则的项目目录")'],
                capture_output=True, timeout=180)
            self.selected_folder = result.stdout.decode().strip() if result.returncode == 0 else ""
            return {"path": self.selected_folder}
        if self.read_only:
            raise ValueError("只读模式下不能修改。")
        if action == "settings":
            values = self.validate_settings(data)
            old = self.settings
            self.settings = values
            try:
                self.refresh()
                self._save(settings=values)
            except Exception:
                self.settings, self.cache = old, None
                raise
            return self.snapshot()
        if action == "annotate":
            return self._annotate(data)
        if action == "scene":
            return self._scene(data)
        if action == "dismiss":
            key = _short(data.get("key"), 320)
            if data.get("clear") is True:
                self._save(dismissed=[])
            elif key:
                self._save(dismissed=sorted(set(self.dismissed) | {key}))
            return self._meta()
        if data.get("revision") != self.cache["revision"]:
            raise ValueError("扫描结果已更新，请刷新页面并重新确认。")
        if action in ("preview", "temporary-start", "temporary-end", "temporary-keep"):
            session = None
            if action == "preview":
                changes = self._changes(data)
            else:
                agent = data.get("agent")
                if agent not in CONTROLLABLE:
                    raise ValueError("请选择支持的客户端。")
                if action == "temporary-start":
                    changes, session = additions(self.cache["items"], self.cache["states"], agent,
                                                 self._item(data.get("id")))
                else:
                    active = self.board.temporary().get(agent)
                    if not active or active["id"] != data.get("id"):
                        raise ValueError("临时记录已变化，请重新读取。")
                    if action == "temporary-keep":
                        if data.get("confirm") is not True:
                            raise ValueError("请确认保留当前设置。")
                        self.board.keep_temporary(agent, active["id"])
                        return self._sync(committed=True)
                    changes, session = removals(self.cache["items"], self.cache["states"], active)
            # Prevent an old view of the *other* enabled entries from making a scene
            # or its dependency summary misleading when a client has edited its file.
            actual = self.board.states(self.cache["items"])
            for agent in {c["agent"] for c in changes}:
                if any(before.get(agent) != actual.get(key, {}).get(agent)
                       for key, before in self.cache["states"].items()):
                    raise ValueError("个人配置或入口已变化，请重新扫描后再预览。")
            warnings = impacts(self.cache["items"], actual, changes)
            if session and warnings:
                raise ValueError("会影响仍在使用的依赖 " + warnings[0]["dependency"] + "，请先核对或保留当前设置。")
            preview = self.board.preview(self.cache["items"], changes, session)
            preview["impacts"] = warnings
            self.pending = (preview["token"], copy.deepcopy(changes))
            return preview
        if action == "apply":
            token = _short(data.get("token"), 256)
            if not self.pending or token != self.pending[0] or data.get("confirm") is not True:
                raise ValueError("预览已失效，请再次查看变更。")
            _, changes = self.pending
            self.pending = None
            self.board.apply(self.cache["items"], changes, token)
        elif action == "undo":
            if data.get("confirm") is not True:
                raise ValueError("请先确认撤销。")
            self.board.undo(_short(data.get("id"), 160))
        else:
            raise ValueError("不支持此项操作。")
        return self._sync(committed=True)

    def _verify(self, data):
        agent = data.get("agent")
        if agent not in CONTROLLABLE:
            raise ValueError("不支持此客户端。")
        if not self.verifying.acquire(blocking=False):
            raise ValueError("已有一项清单核对正在进行，请稍后再试。")
        try:
            with self.lock:
                snapshot = self._sync()
                if data.get("revision") != snapshot["revision"]:
                    raise ValueError("个人配置已变化，请刷新并再次核对。")
                project = None
                raw = _short(data.get("project", ""), 2048)
                if raw:
                    paths = {entry["project"] for item in snapshot["items"] for entry in item["entries"]
                             if entry["scope"] == "project" and entry.get("project")}
                    if self.selected_folder and not self.demo:
                        paths.add(self.selected_folder)
                    if agent != "codex" or raw not in paths:
                        raise ValueError("请选择扫描过的 Codex 项目或通过系统选择文件夹。")
                    checked = self.validate_settings({"projects": [raw]})["projects"][0]
                    project = Path(checked)
                    if not project.is_dir():
                        raise ValueError("找不到所选的项目文件夹。")
            # Do not block other views while a CLI initializes.
            records, errors = client_list(agent, self.home, project)
            with self.lock:
                if self._sync()["revision"] != snapshot["revision"]:
                    raise ValueError("核对期间内容已变，请刷新后重试。")
            return {**compare(agent, snapshot, records, errors), "checkedAt": now(),
                    "project": str(project or ""), "revision": snapshot["revision"]}
        finally:
            self.verifying.release()

    def request(self, action, data):
        if not isinstance(data, dict):
            raise ValueError("请求内容格式不正确。")
        if action.startswith("eval-"):
            # An evaluation can run for minutes. Never hold the catalog's lock while waiting for Codex.
            with self.lock:
                if self.evaluations is None:
                    from .evaluation import Evaluations
                    self.evaluations = Evaluations(self)
            return self.evaluations.request(action, data)
        if action == "verify":
            return self._verify(data)
        with self.lock:
            return self._dispatch(action, data)
