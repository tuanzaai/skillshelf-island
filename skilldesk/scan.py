"""Read-only, offline inventory. Never import a skill or expose its Markdown body."""
import hashlib
import json
import os
import re
import stat
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .discovery import Discovery, _SKILL_FILES, _SKIP, _private
from .dependencies import declarations
from .resources import inspect_resources

try:
    import yaml
except ImportError:
    yaml = None

MAX_FILE = 2 * 1024 * 1024
MAX_HEADER = 64 * 1024
MAX_ITEMS = 6000
MAX_BYTES = 128 * 1024 * 1024
MAX_PACKAGE = 8 * 1024 * 1024
_SCOPE = ("user", "project", "system", "plugin", "source", "market")
_LOCAL_TIME = datetime.now().astimezone().tzinfo
_SOURCES = {
    "user": "本机用户目录", "system": "应用内置", "plugin": "插件目录",
    "project": "项目目录", "source": "开发副本", "market": "插件市场缓存",
}
_RULE_DESCRIPTIONS = {
    "agents.md": "项目协作与工作指令", "agents.override.md": "覆盖同级 AGENTS.md 的工作指令",
    "agent.md": "自定义指令文件，平台读取方式待确认",
    "claude.md": "Claude Code 工作指令", "claude.local.md": "Claude Code 本地指令",
    "gemini.md": "Gemini 上下文指令", "copilot-instructions.md": "Copilot 工作指令",
    "codebuddy.md": "CodeBuddy 工作指令",
}
_REDACT = re.compile(
    r"(?i)\b(?:sk-[a-z0-9_-]{16,}|gh[pousr]_[a-z0-9_]{12,}|github_pat_[a-z0-9_]{12,}|"
    r"bearer\s+[a-z0-9._~-]{12,}|(?:api[_-]?key|access[_-]?token|password|secret)"
    r"\s*[:=]\s*['\"]?[^\s,;]{5,}|https?://[^/\s]*@)")


def _text(value, limit=256):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    return _REDACT.sub("•••", " ".join(str(value).split()))[:limit]


def _iso(timestamp):
    if timestamp is None:
        return ""
    try:
        # Repeated astimezone() calls can cost seconds for a large marketplace on macOS.
        zone = _LOCAL_TIME
        if time.daylight:
            offset = getattr(time.localtime(timestamp), "tm_gmtoff", None)
            if offset is not None:
                zone = timezone(timedelta(seconds=offset))
        return datetime.fromtimestamp(timestamp, zone).isoformat(timespec="seconds")
    except (OSError, ValueError, OverflowError):
        return ""


def _basic_yaml(text):
    """Fallback for a plain mapping, one nested level and block descriptions."""
    result, parent, block = {}, None, None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        indented = raw[:1].isspace()
        if block and indented:
            result[block] += " " + line
            continue
        if not indented:
            parent, block = None, None
        key, sep, value = line.partition(":")
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        if value and not value.startswith(('"', "'", "[", "{")):
            value = re.split(r"\s+#", value, maxsplit=1)[0]
            if re.search(r":(?:\s|$)", value):
                return {}
        if not indented and key in ("name", "description") and value.startswith(("[", "{", "!")):
            return {}
        if not indented and key == "description":
            block = key
            result[key] = "" if value in ("|", ">", "|-", ">-", "|+", ">+") else value
        elif not value and not indented:
            result[key] = parent = {}
        elif value in ("|", ">", "|-", ">-", "|+", ">+") and not indented:
            result[key], block = "", key
        elif not indented or parent is not None:
            (parent if indented else result)[key] = value.strip("\"'")
    if isinstance(result.get("description"), str):
        result["description"] = result["description"].strip("\"'")
    return result


def _mapping(text):
    # Skill manifests need only mappings and text scalars. Avoid expanding YAML
    # aliases/merge keys in untrusted front matter from downloaded packages.
    if re.search(r"(?:^|:\s+|-\s+|\[\s*|,\s*)[&*][\w-]+(?:\s|$|,|\])", text, re.MULTILINE):
        return {}
    if yaml is None:
        return _basic_yaml(text)
    try:
        parsed = yaml.load(text, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
        return parsed if isinstance(parsed, dict) else {}
    except (yaml.YAMLError, ValueError, RecursionError, OverflowError):
        return {}


def _as_bool(value, default):
    if isinstance(value, bool):
        return value
    return {"true": True, "false": False, "yes": True, "no": False,
            "1": True, "0": False, "on": True, "off": False}.get(_text(value).lower(), default)


def _small_read(path, maximum):
    """Reject non-files and links at the open boundary. Read at most maximum bytes."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size > maximum:
            raise ValueError("不支持的类型或文件过大")
        raw = stream.read(maximum + 1)
        if len(raw) > maximum:
            raise ValueError("文件过大")
        return raw, st


def _lock_entries(discovery):
    loc = discovery.resolve(discovery.home / ".agents/.skill-lock.json", optional=True)
    if not loc or loc.name != ".skill-lock.json":
        return {}
    try:
        lock = json.loads(_small_read(loc, MAX_FILE)[0])
        skills = lock.get("skills") if isinstance(lock, dict) else {}
        return skills if isinstance(skills, dict) else {}
    except (ValueError, OSError, RecursionError):
        discovery.warn("无法读取 .agents 安装来源记录，已保留目录信息。")
        return {}


def _visibility(directory, risks):
    setup = directory / "agents" / "openai.yaml"
    if setup.parent.is_symlink() or setup.is_symlink():
        risks.append("agents/openai.yaml 使用链接，自动调用设置待核对")
        return "", True
    if not setup.is_file():
        return "", True
    try:
        raw = _small_read(setup, MAX_HEADER)[0].decode("utf-8-sig")
        config = _mapping(raw)
        if not config and raw.strip():
            raise ValueError("格式错误")
    except (ValueError, OSError):
        risks.append("无法解析 agents/openai.yaml，自动调用设置待核对")
        return "", True
    interface, policy = config.get("interface"), config.get("policy")
    title = _text(interface.get("display_name")) if isinstance(interface, dict) else ""
    implicit = policy.get("allow_implicit_invocation") if isinstance(policy, dict) else None
    return title, _as_bool(implicit, True)


def _development(data, meta):
    """Return explicit author-supplied provenance only, never installation evidence."""
    platform = day = ""
    for source in (data, meta):
        for key in ("development_platform", "created_by_agent"):
            value = source.get(key)
            if isinstance(value, str) and value.lower() not in ("true", "false", "null", "~"):
                platform = platform or _text(value, 120)
        for key in ("created_at", "created"):
            value = str(source.get(key, "")).strip() if isinstance(source.get(key), (str, date)) else ""
            if not day and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                try:
                    day = date.fromisoformat(value).isoformat()
                except ValueError:
                    continue
    return {"developmentPlatform": platform, "developmentDay": day}


def _skill_metadata(path, text, home, risks, budget):
    # Keep the original description for matching, never the instructions themselves.
    found = re.match(r"\A---[ \t]*\r?\n(.*?)^(?:---|\.\.\.)[ \t]*\r?$",
                     text[:MAX_HEADER], re.DOTALL | re.MULTILINE)
    data = _mapping(found[1]) if found else {}
    name, description = _text(data.get("name")), _text(data.get("description"), 2400)
    valid = bool(isinstance(data.get("name"), str) and isinstance(data.get("description"), str)
                 and name and description and "/" not in name and "\\" not in name)
    diagnostics = []
    if not valid:
        risks.append("文件头缺失、格式错误，或缺少名称和用途")
        if not found:
            reason = "文件开头没有找到成对的 --- 标记，或文件头超过读取上限。"
        elif not data:
            reason = "文件头为空、格式异常或包含当前解析器不支持的写法。"
        elif not name or not isinstance(data.get("name"), str) or "/" in name or "\\" in name:
            reason = "name 为空、不是文本或包含路径分隔符。"
        else:
            reason = "description 为空或不是文本。"
        diagnostics.append(dict(code="header", category="entry", level="problem", title="入口信息不完整",
                                evidence=reason, hint="核对 SKILL.md 文件头中的名称、用途和缩进。修正后重新体检。"))
    elif not text[found.end():].strip():
        diagnostics.append(dict(code="empty", category="entry", level="review", title="技能正文为空",
                                evidence="只有文件头，没有读到执行说明。", hint="核对是否缺少说明，或这是有意保留的空入口。"))
    meta = data.get("metadata")
    if not isinstance(meta, dict):
        meta = {}
    visibility = []
    title, implicit = _visibility(path.parent, visibility)
    for note in visibility:
        diagnostics.append(dict(code="policy", category="entry", level="review", title="调用策略待核对",
                                evidence=note, hint="确认 agents/openai.yaml 可读取，并核对格式和调用设置。", agent="codex"))
    risks.extend(visibility)
    checks, resource_issues = inspect_resources(path, text, home, budget)
    diagnostics.extend(resource_issues)
    risks.extend(i["title"] + " · " + i["evidence"] for i in resource_issues[:4])
    requirements = meta.get("requires", data.get("requires"))
    if requirements == "":
        requirements = meta
    if isinstance(requirements, dict):
        checks["runtime"] = _text(requirements.get("runtime"), 240)
        checks["environment"] = bool(requirements.get("env"))
    checks["model"] = _text(data.get("model") or meta.get("model"), 100)
    if checks["partial"]:
        diagnostics.append(dict(code="partial", category="resource", level="review", title="部分资源未核对",
                                evidence="正文、引用数或问题数超过单次静态检查上限。",
                                hint="已保留核对过的结果。请在原文中确认剩余的资源引用。"))
    return {
        "checks": checks, "diagnostics": diagnostics,
        **_development(data, meta),
        **declarations(data, meta),
        "name": name or path.parent.name, "displayName": title, "description": description,
        "version": _text(data.get("version") or meta.get("version"), 80),
        "author": _text(data.get("author") or meta.get("author"), 150),
        "compatibility": _text(data.get("compatibility"), 500),
        "disableModelInvocation": _as_bool(data.get("disable-model-invocation"), False),
        "userInvocable": _as_bool(data.get("user-invocable"), True),
        "allowImplicitInvocation": implicit, "valid": valid,
    }


def _package(path, initial_hash, mtime, budget, resources=None):
    """Compare known code and resource trees, never following aliases or unbounded data."""
    digest = hashlib.sha256(initial_hash.encode())
    left, count = min(budget[0], MAX_PACKAGE), 0
    folders = ("agents", "scripts", "references", "assets", "templates", "playbooks")
    errors = []
    for folder in folders:
        base = path.parent / folder
        if base.is_symlink():
            return "", ""
        if not base.is_dir():
            continue
        for dirname, subdirs, files in os.walk(base, followlinks=False, onerror=errors.append):
            subdirs[:] = sorted(d for d in subdirs if not d.startswith(".") and d.casefold() not in _SKIP)
            count += len(subdirs) + len(files)
            if count > 240 or errors or any((Path(dirname) / d).is_symlink() for d in subdirs):
                return "", ""
            for name in sorted(files):
                if (name.startswith(".")
                        or name.lower().endswith((".pyc", ".key", ".pem", ".p12", ".jsonl", ".ndjson",
                                                  ".db", ".sqlite", ".log", ".pb"))
                        or name.lower().startswith(("secret", "credential", "auth.", "token."))):
                    continue
                resource = Path(dirname) / name
                if resource.is_symlink():
                    return "", ""
                try:
                    blob, st = _small_read(resource, min(left, MAX_FILE))
                except (OSError, ValueError):
                    return "", ""
                left -= len(blob)
                budget[0] -= len(blob)
                relative = resource.relative_to(path.parent).as_posix()
                file_digest = hashlib.sha256(blob).digest()
                digest.update(relative.encode("utf-8", "replace") + b"\0")
                digest.update(file_digest)
                if resources is not None:
                    resources[relative] = file_digest
                mtime = max(mtime, st.st_mtime)
    return ("", "") if errors else (digest.hexdigest(), _iso(mtime))


def _resource_snapshot(record):
    if not isinstance(record, dict) or record.get("kind") != "skill" or not record.get("packageHash"):
        return None
    path = Path(record["path"])
    if (not path.is_absolute() or path.name.casefold() not in _SKILL_FILES
            or _private(path) or path.resolve(strict=True) != path):
        return None
    body, st = _small_read(path, MAX_FILE)
    main_digest = hashlib.sha256(body).hexdigest()
    if main_digest != record.get("hash"):
        return None
    resources = {}
    digest, _ = _package(path, main_digest, st.st_mtime, [MAX_PACKAGE], resources)
    if not digest or digest != record["packageHash"]:
        return None
    return resources


def compare_resources(a, b):
    """Compare two catalog records on demand. Paths describe changes from a to b."""
    unavailable = {"available": False, "changes": []}
    try:
        left = _resource_snapshot(a)
        right = _resource_snapshot(b) if left is not None else None
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return unavailable
    if left is None or right is None:
        return unavailable
    changes = []
    for name in sorted(left.keys() | right.keys()):
        if left.get(name) != right.get(name):
            kind = "added" if name not in left else "removed" if name not in right else "changed"
            changes.append({"path": name, "kind": kind})
    return {"available": True, "changes": changes}


def _record(discovery, real, candidate, body, st, package_budget, reference_budget):
    folder = real.parent.stat()
    risks = []
    content_hash = hashlib.sha256(body).hexdigest()
    text = body.decode("utf-8-sig")
    if "\0" in text:
        raise ValueError("非文本文件")
    meta = {
        "name": real.name, "displayName": "", "version": "", "author": "",
        "developmentPlatform": "", "developmentDay": "",
        "description": _RULE_DESCRIPTIONS.get(real.name.lower(), "项目工作指令"),
        "compatibility": "", "valid": True, "userInvocable": False,
        "disableModelInvocation": False, "allowImplicitInvocation": False,
    }
    if candidate.kind == "skill":
        meta = _skill_metadata(real, text, discovery.home, risks, reference_budget)
    # A rule may link to the same document as a skill. They have different roles.
    identity = os.fsencode(real) if candidate.kind == "skill" else b"rule\0" + os.fsencode(real)
    record = {
        **meta, "id": hashlib.sha256(identity).hexdigest()[:24],
        "kind": candidate.kind, "path": str(real), "entries": [], "risks": risks,
        "created": _iso(getattr(st, "st_birthtime", None)), "modified": _iso(st.st_mtime),
        "folderCreated": _iso(getattr(folder, "st_birthtime", None)),
        "folderModified": _iso(folder.st_mtime), "installedAt": "",
        "size": st.st_size, "hash": content_hash, "packageHash": "", "packageModified": "",
    }
    if candidate.kind == "skill" and candidate.scope in ("user", "project", "source"):
        digest, modified = _package(real, content_hash, st.st_mtime, package_budget)
        record.update(packageHash=digest, packageModified=modified)
    return record


def _finalize(record, home, lock):
    entries = record["entries"]
    entries.sort(key=lambda e: (_SCOPE.index(e["scope"]), e["link"], e["path"]))
    first = entries[0]
    record.update(scope=first["scope"], project=first["project"],
                  source=_SOURCES[first["scope"]],
                  disabledFile=all(e["disabledFile"] for e in entries))
    if record["kind"] != "skill":
        return
    for e in entries:
        folder = Path(e["path"]).parent
        if folder.parent == home / ".agents/skills" and folder.name == record["name"]:
            meta = lock.get(folder.name, {})
            if isinstance(meta, dict):
                source = _text(meta.get("source"), 180)
                if source:
                    record["source"] = source.partition("?")[0]
                record["installedAt"] = _text(meta.get("installedAt"), 40)


def scan(home, projects=(), include_plugins=True, *, include_market=False):
    """Inventory skills by physical file with all observed paths and scopes attached.

    The caller decides platform enablement. Files in caches or source directories are
    not evidence that a skill is enabled. No supplied Markdown is ever executed.
    """
    finder = Discovery(home, projects, include_plugins, include_market)
    lock = _lock_entries(finder)
    records, paths = {}, set()
    bytes_left, package_budget, reference_budget = MAX_BYTES, [MAX_BYTES], [24000]
    for candidate in finder.files():
        path = candidate.path
        if path in paths:
            continue
        if len(records) >= MAX_ITEMS or bytes_left <= 0:
            finder.warn("已到扫描数量或读取上限，部分文件未列出。请减少目录后重试。")
            break
        paths.add(path)
        real = finder.resolve(path)
        if real is None:
            finder.missed(candidate, "link")
            continue
        if candidate.kind == "skill" and real.name.casefold() not in _SKILL_FILES:
            finder.warn(f"技能文件链接指向非 SKILL.md 路径：{path}")
            finder.missed(candidate, "link")
            continue
        if candidate.kind == "rule" and real.suffix.casefold() not in (".md", ".mdc"):
            finder.warn(f"规则链接指向非 Markdown 文件：{path}")
            continue
        try:
            st = real.stat()
            if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE:
                finder.warn(f"跳过非普通文件或超过 2 MB 的条目：{path}")
                finder.missed(candidate, "size")
                continue
            identity = (candidate.kind, st.st_dev, st.st_ino)
            if identity not in records:
                body, st = _small_read(real, min(bytes_left, MAX_FILE))
                bytes_left -= len(body)
                records[identity] = _record(finder, real, candidate, body, st, package_budget, reference_budget)
            item = records[identity]
        except (OSError, ValueError, RecursionError):
            finder.warn(f"文件不可读或编码异常：{path}")
            finder.missed(candidate, "read")
            continue
        entry = {"path": str(path), "agents": list(candidate.agents),
                 "link": path != real, "scope": candidate.scope, "project": candidate.project,
                 "conflict": candidate.conflict,
                 "disabledFile": path.name.lower().endswith(".disabled")}
        item["entries"].append(entry)
        if candidate.conflict:
            issue = "同一目录同时包含 SKILL.md 和 SKILL.md.disabled，请先核对"
            item["valid"] = False
            if issue not in item["risks"]:
                item["risks"].append(issue)
                item["diagnostics"].append(dict(code="conflict", category="entry", level="problem",
                    title="同一目录有两份入口", evidence=issue, hint="先确认哪份是有效版本，使用原管理工具处理，避免覆盖文件。"))
    for record in records.values():
        _finalize(record, finder.home, lock)
    return {
        "items": list(records.values()), "warnings": finder.warnings, "missedSkills": finder.missed_skills,
        "directories": finder.directories, "projects": [str(p) for p in finder.projects],
    }
