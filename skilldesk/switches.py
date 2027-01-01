"""Preview, confirm and undo personal Skill settings without moving shared files."""

import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import threading
import time
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .configio import CLAUDE_MODES, CONFIGS, STALE, Config, File, read, replace
from .scan import MAX_FILE, _small_read, _visibility


_ROOTS = {
    "codex": (".agents/skills", ".codex/skills"),
    "gemini": (".agents/skills", ".gemini/skills"),
    "claude": (".claude/skills",),
}
_NOTES = {
    "codex": "按文件路径单独设置。保存后请重启 Codex。",
    "gemini": "按名称应用到 Gemini CLI。保存后可执行 /skills reload。",
    "claude": "按名称更新 Claude Code 的个人设置。项目策略可能覆盖它，建议新建会话核对。",
}
_BACKUP_ID = re.compile(r"\d{19}-[a-f0-9]{12}")
_DETAIL_FIELDS = ("name", "agent", "before", "after")


def _state(value, reason, options=()):
    return {"state": value, "reason": reason, "options": list(options), "writable": bool(options)}


def _user_paths(item, agent):
    return [Path(e["path"]) for e in item["entries"]
            if agent in e["agents"] and e.get("scope", item["scope"]) == "user"
            and not e.get("disabledFile")]


def _priority(home, agent, paths):
    """Shared aliases take precedence over ~/.gemini/skills at the user tier."""
    return int(agent == "gemini" and any(home / ".agents/skills" in p.parents for p in paths))


def _index(home, items):
    users = defaultdict(dict)
    projects = set()
    for it in items:
        if it["kind"] != "skill":
            continue
        for entry in it["entries"]:
            for agent in entry["agents"]:
                if agent not in CONFIGS or entry.get("disabledFile"):
                    continue
                key = (agent, it["name"].lower() if agent == "gemini" else it["name"])
                scope = entry.get("scope", it["scope"])
                if scope == "project":
                    projects.add(key)
                if scope == "user":
                    users[key][it["id"]] = _priority(home, agent, _user_paths(it, agent))
    return users, projects


def _personal(config, item):
    agent, doc, name = config.agent, config.doc, item["name"]
    if agent == "codex":
        mode = "on" if item.get("allowImplicitInvocation", True) else "manual"
        current, reason = mode, "个人配置未禁用"
        index = config.match(item["path"], name)
        if index >= 0:
            rule = config.rules[index]
            current = mode if rule["enabled"] else "off"
            reason = ("文件" if "path" in rule else "同名") + "规则" + ("启用" if rule["enabled"] else "禁用")
        if mode == "manual":
            reason += "。Skill 策略仅允许手动调用"
        result = _state(current, reason, (mode, "off"))
        result["omitDescriptions"] = doc.get("features", {}).get("omit_skill_descriptions", True)
        return result
    if agent == "gemini":
        skills = doc.get("skills", {})
        if not doc.get("admin", {}).get("skills", {}).get("enabled", True):
            return {**_state("off", "管理员设置已禁用所有 Skills。"), "configurationUnavailable": True}
        if not skills.get("enabled", True):
            return {**_state("off", "已关闭整个 Skills 功能。"), "configurationUnavailable": True}
        if name.lower() in config.disabled:
            return _state("off", "列入了 Gemini CLI 的禁用名单。", ("on", "off"))
        return _state("on", "个人设置未禁用此名称。", ("on", "off"))
    denied = doc.get("permissions", {}).get("deny", [])
    if any(rule.strip() in {"Skill", "Skill(*)"} for rule in denied):
        return {**_state("unknown", "权限规则限制了所有 Skill 调用，请在 /permissions 核对。"),
                "configurationUnavailable": True}
    if any(rule.strip() in {f"Skill({name})", f"Skill({name} *)",
                            f"Skill(skill:{name})"} for rule in denied):
        return {**_state("unknown", "Claude Code 的权限规则限制了调用，请先在 /permissions 核对。"),
                "restriction": "policy"}
    overrides = doc.get("skillOverrides", {})
    mode = {v: k for k, v in CLAUDE_MODES.items()}[overrides.get(name, "on")]
    manual = item.get("disableModelInvocation", False)
    user = item.get("userInvocable", True)
    if not user and (manual or mode == "manual"):
        return {**_state("off", "文件限制手动调用，自动调用也已关闭。"), "restriction": "invocation"}
    if manual and mode != "off":
        mode = "manual"
    if manual:
        options = ("manual", "off")
    else:
        options = ("on", "name-only", "manual", "off") if user else ("on", "name-only", "off")
    reason = {"on": "个人设置未禁用。", "name-only": "仅在列表显示名称。",
              "off": "Claude Code 个人设置已关闭此名称。", "manual": "只允许手动调用。"}[mode]
    if not user:
        reason += "此 Skill 不支持手动调用。"
    return _state(mode, reason, options)


def _status(home, item, agent, configs, index):
    if item["kind"] != "skill":
        return _state("available", "这是规则文件，不适用 Skill 开关。")
    paths = _user_paths(item, agent)
    if not paths:
        if any(e.get("disabledFile") and agent in e["agents"] for e in item["entries"]):
            return _state("off", "入口文件被改名，请用原工具恢复。")
        return _state("available", "仅发现文件。项目、系统、插件及来源目录不支持全局切换。")
    if agent not in configs:
        return _state("available", "仅发现入口，请到原平台核对使用状态。")
    if not item.get("valid", True):
        return _state("broken", "入口文件未通过解析，暂时无法切换。")
    if any(e.get("conflict") for e in item["entries"] if agent in e["agents"]):
        return _state("broken", "发现冲突入口，暂时无法切换。")
    name = item["name"]
    if not name.strip() or len(name) >= 256 or "•••" in name or re.search(r"[\x00-\x1f/\\]", name):
        return _state("unknown", "Skill 名称异常，暂时无法切换。")
    config = configs[agent]
    if config.error:
        return {**_state("unknown", config.error), "configurationUnavailable": True}
    try:
        for path in paths:
            if not _valid_entry(home, agent, path) or not path.samefile(item["path"]):
                return _state("broken", "入口位置或指向已变化，请重新扫描。")
            if agent == "codex" and str(path.resolve(strict=True)) != item["path"]:
                return _state("unknown", "硬链接有多个文件路径，不能按单一路径切换。")
    except (OSError, RuntimeError, ValueError):
        return _state("broken", "找不到入口文件，请重新扫描。")
    key = (agent, name.lower() if agent == "gemini" else name)
    peers = index[0][key]
    if len(peers) > 1 and agent != "codex":
        if peers[item["id"]] < max(peers.values()):
            return _state("shadowed", "Gemini CLI 优先读取共享目录中的同名版本。")
        if len([p for p in peers.values() if p == peers[item["id"]]]) > 1:
            return _state("unknown", "同一平台有多个同名入口，无法独立切换。")
    result = _personal(config, item)
    if agent != "codex" and len(peers) > 1:
        result["reason"] += " 名称开关也作用于同名副本。"
    if agent != "codex" and key in index[1]:
        result["reason"] += " 该名称也出现在项目中，个人设置可能影响项目。"
    if config.read_only and result["writable"]:
        result.update(writable=False, options=[], reason=result["reason"] + " " + config.read_only)
    return result


def _valid_entry(home, agent, path):
    if path.name != "SKILL.md" or path.is_symlink() or not path.is_file():
        return False
    for root in _ROOTS[agent]:
        if home / root not in path.parents:
            continue
        parts = path.relative_to(home / root).parts
        if any(p.startswith(".") for p in parts):
            return False
        return agent == "codex" or len(parts) == 2
    return False


def _settings(home, items):
    configs = {a: Config(home, a) for a in CONFIGS}
    index = _index(home, items)
    states = {}
    for item in items:
        agents = sorted({a for entry in item["entries"] for a in entry["agents"]})
        states[item["id"]] = {
            a: _status(home, item, a, configs, index) for a in agents
        }
    return configs, states


def _stamp(item, agent):
    """Bind confirmation to the scanned file, not only the browser's cached id."""
    path = Path(item["path"])
    try:
        data, info = _small_read(path, MAX_FILE)
        digest = hashlib.sha256(data).hexdigest()
        if digest != item.get("hash", digest):
            raise ValueError(STALE)
        if agent == "codex" and "allowImplicitInvocation" in item:
            risks = []
            _, implicit = _visibility(path.parent, risks)
            if risks or implicit != item["allowImplicitInvocation"]:
                raise ValueError(STALE)
    except (OSError, ValueError, RuntimeError):
        raise ValueError(STALE) from None
    return (info.st_dev, info.st_ino, digest, info.st_mtime_ns, info.st_ctime_ns)


class _Incomplete(ValueError):
    """At least one external change prevented automatic compensation."""


def _write_batch(paths, before, after, marker):
    """Cross-file replacement with guarded compensation on partial failure."""
    applied = []
    try:
        for agent, dest in after.items():
            replace(paths[agent], before[agent], dest)
            applied.append(agent)
        if any(read(paths[a]) != after[a] for a in applied):
            raise ValueError(STALE)
        replace(marker, File(), File(b"1"))
    except (OSError, ValueError) as error:
        failed = []
        for agent in reversed(applied):
            try:
                replace(paths[agent], after[agent], before[agent])
            except (OSError, ValueError):
                failed.append(agent)
        if failed:
            raise _Incomplete("部分变更需要人工恢复，请检查本地备份和这些平台：" + "、".join(failed)) from None
        if isinstance(error, ValueError):
            raise
        raise ValueError("写入失败，已回退本次变更。请检查目录权限。") from None


class Switchboard:
    """All write APIs consume a one-use preview or the latest protected backup."""

    def __init__(self, home, data_dir):
        self.home = Path(home).resolve()
        self.root = Path(data_dir).absolute() / "switch-backups"
        self.paths = {agent: self.home / path for agent, path in CONFIGS.items()}
        self._lock = threading.RLock()
        self._pending = {}

    def states(self, items):
        with self._lock:
            return _settings(self.home, items)[1]

    def _plan(self, items, changes, session=None):
        if not isinstance(changes, list) or not 1 <= len(changes) <= 5000:
            raise ValueError("请选择要切换的 Skill。")
        configs, states = _settings(self.home, items)
        by_id = {it["id"]: it for it in items}
        edits = defaultdict(dict)
        rows, versions, seen = [], [], set()
        for change in changes:
            if not isinstance(change, dict) or not all(
                isinstance(change.get(k), str) for k in ("id", "agent", "state")
            ):
                raise ValueError("变更信息不完整。")
            rid, agent, dest = change["id"], change["agent"], change["state"]
            state = states.get(rid, {}).get(agent)
            if not state or not state["writable"]:
                raise ValueError(state["reason"] if state else "此入口已失效，请重新扫描。")
            if dest not in state["options"]:
                raise ValueError("此平台不支持所选的 Skill 状态。")
            if (rid, agent) in seen:
                raise ValueError("同一入口包含重复指令，请重新选择。")
            seen.add((rid, agent))
            if dest == state["state"]:
                continue
            item = by_id[rid]
            key = item["path"] if agent == "codex" else item["name"]
            if key in edits[agent]:
                raise ValueError("两个指令涉及同一设置，请检查同名副本。")
            edits[agent][key] = (item["name"], dest)
            note = _NOTES[agent]
            if "副本" in state["reason"] or "项目" in state["reason"]:
                note += " " + state["reason"]
            rows.append({
                "id": rid, "name": item["name"], "path": item["path"], "agent": agent,
                "before": state["state"], "after": dest, "file": str(self.paths[agent]), "note": note,
            })
            versions.append(_stamp(item, agent))
        if not rows:
            raise ValueError("所选状态与当前配置一致，无需应用。")
        live = self.temporary()
        for agent in edits:
            active = live.get(agent)
            if session and session["agent"] == agent:
                if session["action"] == "start":
                    if active:
                        raise ValueError("请先结束该平台已有的临时使用。")
                    affected = {m["id"] for m in session["members"] if m["added"]}
                else:
                    if not active or active["id"] != session["start"]:
                        raise ValueError("临时记录已变化，请重新扫描。")
                    affected = {m["id"] for m in active["members"] if m["added"]}
                if len(edits) != 1 or affected != {r["id"] for r in rows}:
                    raise ValueError(STALE)
            elif active and any((m["id"], agent) in seen for m in active["members"]):
                raise ValueError("该入口正用于临时任务，请先在快捷面板结束临时使用。")
        before = {a: configs[a].original for a in edits}
        after = {a: configs[a].render(values) for a, values in edits.items()}
        # In the absence of intervening changes restore the exact bytes, including
        # comments and an originally absent settings file. Otherwise patch only our keys.
        if session and session["action"] == "end":
            agent = session["agent"]
            folder, original = next(pair for pair in self._records() if pair[1]["id"] == session["start"])
            old = original["files"][agent]
            if before[agent].digest == old["after"]:
                previous = File(read(folder / agent).data, old["mode"])
                if previous.digest != old["before"]:
                    raise ValueError("临时使用的备份已损坏，已停止恢复。")
                after[agent] = previous
        warnings = list(dict.fromkeys(row["note"] for row in rows))
        payload = [rows, versions, session, {a: (before[a].digest, after[a].digest) for a in edits}]
        signature = hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).digest()
        return {"changes": rows, "warnings": warnings}, signature, before, after

    def preview(self, items, changes, session=None):
        with self._lock:
            result, signature, _, _ = self._plan(items, changes, session)
            now = time.monotonic()
            self._pending = {k: v for k, v in self._pending.items() if v[0] > now}
            if len(self._pending) >= 32:
                self._pending.pop(next(iter(self._pending)))
            token = secrets.token_urlsafe(32)
            self._pending[token] = (now + 600, signature, session)
            return {**result, "token": token}

    @contextmanager
    def _transaction(self):
        try:
            if self.root.parent.is_symlink():
                raise ValueError("备份根目录不能是符号链接。")
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._private(self.root)
            fd = os.open(self.root / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                os.close(fd)
        except OSError:
            raise ValueError("本地备份或配置文件不可访问，请检查权限后重试。") from None

    @staticmethod
    def _private(path):
        info = path.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077):
            raise ValueError("备份目录必须是当前用户的私有目录，不能为符号链接。")

    def apply(self, items, changes, token):
        with self._lock:
            pending = self._pending.pop(token, None) if isinstance(token, str) else None
            if not pending or pending[0] <= time.monotonic():
                raise ValueError("预览已过期，请再次预览。")
            with self._transaction():
                session = pending[2]
                result, signature, before, after = self._plan(items, changes, session)
                if signature != pending[1]:
                    raise ValueError(STALE)
                key = f"{time.time_ns()}-{secrets.token_hex(6)}"
                folder = self.root / key
                folder.mkdir(mode=0o700)
                files = {}
                for agent, snapshot in before.items():
                    files[agent] = {"before": snapshot.digest, "after": after[agent].digest,
                                    "mode": snapshot.mode}
                    if snapshot.data is not None:
                        replace(folder / agent, File(), File(snapshot.data))
                meta = {
                    "id": key, "home": str(self.home), "count": len(result["changes"]),
                    "time": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "files": files, "version": 2,
                    "details": [{k: row[k] for k in _DETAIL_FIELDS} for row in result["changes"]],
                }
                if session:
                    meta["temporary"] = session
                replace(folder / "meta.json", File(), File(json.dumps(meta, ensure_ascii=False).encode()))
                try:
                    _write_batch(self.paths, before, after, folder / "committed")
                except _Incomplete:
                    raise
                except ValueError:
                    replace(folder / "failed", File(), File(b"1"))
                    raise
                self._pending.clear()
                return {"backup": key, "count": meta["count"], **result}

    def _records(self):
        if self.root.parent.is_symlink():
            raise ValueError("备份根目录不能是符号链接。")
        if not self.root.exists():
            return
        self._private(self.root)
        for directory in sorted(self.root.iterdir(), reverse=True):
            if not _BACKUP_ID.fullmatch(directory.name):
                continue
            self._private(directory)
            if read(directory / "failed").data is not None:
                continue
            raw = read(directory / "meta.json").data
            if raw is None:
                continue
            try:
                meta = json.loads(raw)
                if (meta["id"] != directory.name or meta["home"] != str(self.home)
                        or not isinstance(meta["count"], int) or not 1 <= meta["count"] <= 5000
                        or not isinstance(meta["time"], str) or meta.get("version", 1) not in (1, 2)
                        or not isinstance(meta["files"], dict) or not meta["files"]
                        or not set(meta["files"]) <= set(CONFIGS)):
                    raise ValueError
                datetime.fromisoformat(meta["time"])
                for file in meta["files"].values():
                    if not (isinstance(file["mode"], int) and 0 <= file["mode"] <= 0o777
                            and re.fullmatch(r"[a-f0-9]{64}|absent", file["before"])
                            and re.fullmatch(r"[a-f0-9]{64}|absent", file["after"])):
                        raise ValueError
                session = meta.get("temporary")
                if session is not None:
                    if (not isinstance(session, dict) or session["agent"] not in meta["files"]
                            or session["action"] not in ("start", "end") or len(meta["files"]) != 1):
                        raise ValueError
                    if session["action"] == "end":
                        if not _BACKUP_ID.fullmatch(session["start"]):
                            raise ValueError
                    else:
                        members = session["members"]
                        if not isinstance(members, list) or not members:
                            raise ValueError
                        for member in members:
                            if (not isinstance(member, dict) or not isinstance(member["id"], str)
                                    or not isinstance(member["name"], str) or not isinstance(member["hash"], str)
                                    or type(member["added"]) is not bool or member["mode"] not in CLAUDE_MODES):
                                raise ValueError
                if "details" in meta:
                    if not isinstance(meta["details"], list) or len(meta["details"]) != meta["count"]:
                        raise ValueError
                    for row in meta["details"]:
                        if (set(row) != set(_DETAIL_FIELDS) or row["agent"] not in meta["files"]
                                or row["before"] not in CLAUDE_MODES or row["after"] not in CLAUDE_MODES
                                or not re.fullmatch(r"[^/\\\x00-\x1f]{1,255}", row["name"])):
                            raise ValueError
            except (KeyError, TypeError, ValueError, RecursionError):
                raise ValueError("本地备份记录不完整，无法安全撤销。") from None
            yield directory, meta

    def temporary(self):
        """Rebuild open sessions from committed transactions, including undo and restart."""
        with self._lock:
            opened, ended = {}, set()
            for folder, meta in self._records():
                task = meta.get("temporary")
                if (not task or read(folder / "committed").data is None
                        or read(folder / "undone").data is not None):
                    continue
                if task["action"] == "end":
                    ended.add(task["start"])
                elif meta["id"] not in ended and read(folder / "kept").data is None:
                    opened[task["agent"]] = {**task, "id": meta["id"], "time": meta["time"]}
            return opened

    def keep_temporary(self, agent, start):
        """Dismiss an active session without writing any platform settings."""
        with self._lock, self._transaction():
            active = self.temporary().get(agent)
            if not active or active["id"] != start:
                raise ValueError("临时记录已变化，请重新读取。")
            replace(self.root / start / "kept", File(), File(b"1"))
            self._pending.clear()

    def _restore_plan(self, directory, meta):
        before, restore = {}, {}
        interrupted = meta.get("version") == 2 and read(directory / "committed").data is None
        for agent, file in meta["files"].items():
            current = read(self.paths[agent])
            # A crash may interrupt a multi-file commit. A *finished* commit,
            # on the other hand, must be intact in full before we undo any of it.
            if interrupted and current.digest == file["before"]:
                continue
            if current.digest != file["after"]:
                raise ValueError("配置在应用后发生了变化，已阻止覆盖。")
            previous = File(read(directory / agent).data, file["mode"])
            if previous.digest != file["before"]:
                raise ValueError("备份已损坏，无法安全撤销。")
            before[agent], restore[agent] = current, previous
        return before, restore

    def history(self):
        history, blocked = [], False
        with self._lock:
            try:
                for directory, meta in self._records():
                    undone = read(directory / "undone").data is not None
                    reason = "已撤销" if undone else "请先撤销较新的变更"
                    if not blocked and not undone:
                        try:
                            before, _ = self._restore_plan(directory, meta)
                            reason = "" if before else "已恢复到原配置"
                            blocked = bool(before)
                        except (ValueError, OSError):
                            reason, blocked = "配置已变化或备份不可用，已阻止覆盖。", True
                    history.append({
                        "id": meta["id"], "time": meta["time"], "count": meta["count"],
                        "agents": list(meta["files"]), "canUndo": not reason,
                        "reason": reason, "undone": undone, "details": meta.get("details", []),
                    })
                    if len(history) >= 50:
                        break
            except OSError:
                raise ValueError("无法读取本地备份记录。") from None
        return history

    def undo(self, backup_id):
        if not isinstance(backup_id, str) or not _BACKUP_ID.fullmatch(backup_id):
            raise ValueError("无效的备份编号。")
        with self._lock, self._transaction():
            latest = next((row for row in self.history() if row["canUndo"]), None)
            if not latest or latest["id"] != backup_id:
                raise ValueError("仅能撤销最近一次未被其他修改覆盖的变更。")
            folder, meta = next(pair for pair in self._records() if pair[1]["id"] == backup_id)
            current, restore = self._restore_plan(folder, meta)
            _write_batch(self.paths, current, restore, folder / "undone")
            self._pending.clear()
            return {"restored": backup_id, "count": meta["count"]}
