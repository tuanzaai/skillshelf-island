"""Read and patch the three native, personal skill settings. Never edit a skill."""

import copy
import hashlib
import json
import os
import re
import secrets
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

try:
    import tomllib
except ImportError:  # macOS system Python < 3.11
    try:
        import tomli as tomllib
    except ImportError:
        tomllib = None


CONFIGS = {
    "codex": ".codex/config.toml",
    "gemini": ".gemini/settings.json",
    "claude": ".claude/settings.json",
}
CLAUDE_MODES = {
    "on": "on", "off": "off", "manual": "user-invocable-only", "name-only": "name-only"
}
MAX_CONFIG = 4 * 1024 * 1024
STALE = "文件已变化，请重新扫描并预览。"


@dataclass(frozen=True)
class File:
    data: Optional[bytes] = field(default=None, repr=False)
    mode: int = 0o600

    @property
    def digest(self):
        if self.data is None:
            return "absent"
        return hashlib.sha256(bytes(str(self.mode), "ascii") + b":" + self.data).hexdigest()


def _read_at(fd, name):
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return File()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("不支持链接、目录或特殊配置文件。")
    src = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(src, "rb") as f:
        info = os.fstat(src)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_uid != os.geteuid()):
            raise ValueError("仅支持当前用户拥有的独立常规配置文件。")
        data = f.read(MAX_CONFIG + 1)
        if len(data) > MAX_CONFIG:
            raise ValueError("配置文件过大，已暂停读写。")
        return File(data, info.st_mode & 0o777)


def _parent(path):
    fd = os.open(path.parent, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    if os.fstat(fd).st_uid != os.geteuid():
        os.close(fd)
        raise ValueError("配置目录属于其他用户，已暂停读写。")
    return fd


def read(path):
    """The final file and its parent must not be links. Missing files are OK."""
    fd = _parent(path)
    try:
        return _read_at(fd, path.name)
    finally:
        os.close(fd)


def replace(path, expected, target):
    """Stage in the same directory. Recheck the previous bytes before replacing."""
    if target.data is not None and len(target.data) > MAX_CONFIG:
        raise ValueError("变更后的文件过大，已取消写入。")
    fd = _parent(path)
    tmp = None
    try:
        if target.data is not None:
            name = ".skilldesk-" + secrets.token_hex(12)
            out = os.open(name, os.O_EXCL | os.O_CREAT | os.O_WRONLY, 0o600, dir_fd=fd)
            tmp = name
            with os.fdopen(out, "wb") as stream:
                stream.write(target.data)
                stream.flush()
                os.fchmod(out, target.mode & 0o777)
                os.fsync(out)
        if _read_at(fd, path.name) != expected:
            raise ValueError(STALE)
        if tmp is None:  # Undo the creation of a previously absent config.
            if expected.data is not None:
                os.unlink(path.name, dir_fd=fd)
        else:
            os.replace(tmp, path.name, src_dir_fd=fd, dst_dir_fd=fd)
            tmp = None
    finally:
        if tmp:
            try:
                os.unlink(tmp, dir_fd=fd)
            except FileNotFoundError:
                pass
        os.close(fd)


def _invalid(*args):
    raise ValueError("不支持的技能配置格式。")


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        _invalid()
    return data


def _object(value):
    if not isinstance(value, dict):
        _invalid()
    return value


def _parse(agent, text):
    if agent == "codex":
        if tomllib is None:
            raise ValueError("缺少 TOML 解析器。可使用 Python 3.11+ 或安装 tomli。")
        doc = tomllib.loads(text)
        if not isinstance(_object(doc.get("features", {})).get("omit_skill_descriptions", True), bool):
            _invalid()
        rules = _object(doc.get("skills", {})).get("config", [])
        if not isinstance(rules, list):
            _invalid()
        for rule in rules:
            if set(_object(rule)) not in ({"name", "enabled"}, {"path", "enabled"}):
                _invalid()
            value = rule.get("name", rule.get("path"))
            if not isinstance(value, str) or not value.strip() or not isinstance(rule["enabled"], bool):
                _invalid()
            if "path" in rule and (not Path(value).is_absolute() or "\0" in value):
                _invalid()
    else:
        doc = _object(json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid))
        if agent == "gemini":
            skills = _object(doc.get("skills", {}))
            names = skills.get("disabled", [])
            if not isinstance(names, list) or not all(isinstance(x, str) for x in names):
                _invalid()
            if not isinstance(skills.get("enabled", True), bool):
                _invalid()
            admin = _object(_object(doc.get("admin", {})).get("skills", {}))
            if not isinstance(admin.get("enabled", True), bool):
                _invalid()
        else:
            modes = _object(doc.get("skillOverrides", {}))
            if any(v not in CLAUDE_MODES.values() for v in modes.values()):
                _invalid()
            denied = _object(doc.get("permissions", {})).get("deny", [])
            if not isinstance(denied, list) or not all(isinstance(v, str) for v in denied):
                _invalid()
    return doc


def _json_field(text, key, value):
    """Splice only the top-level property, preserving all unrelated credentials."""
    decoder = json.JSONDecoder()
    newline = "\r\n" if "\r\n" in text else "\n"
    indent = re.search(r'\n([ \t]+)"', text)
    unit = indent.group(1) if indent else "  "
    encoded = json.dumps(value, ensure_ascii=False, indent=unit).replace("\n", newline + unit)
    cursor = text.index("{") + 1
    while True:
        start = re.match(r"\s*", text[cursor:]).end() + cursor
        if text[start] == "}":
            comma = "," if text[cursor - 1] != "{" else ""
            addition = comma + newline + unit + json.dumps(key) + ": " + encoded
            return text[:cursor] + addition + newline + text[start:]
        name, end = decoder.raw_decode(text, start)
        val_start = end + re.match(r"\s*:\s*", text[end:]).end()
        _, cursor = decoder.raw_decode(text, val_start)
        if name == key:
            return text[:val_start] + encoded + text[cursor:]
        sep = cursor + re.match(r"\s*", text[cursor:]).end()
        if text[sep] == ",":
            cursor = sep + 1


_TABLE = re.compile(r"(?m)^[ \t]*\[\[[ \t]*skills[ \t]*\.[ \t]*config[ \t]*]][ \t]*(?:#[^\n\r]*)?\r?$")
_BOOL = re.compile(r"(?m)^[ \t]*enabled[ \t]*=[ \t]*(true|false)[ \t]*(?:#[^\n\r]*)?\r?$")


def _toml_field(text, rules, edits, match):
    """Preserve comments and TOML trivia. Verify the *whole* document after editing."""
    newline = "\r\n" if "\r\n" in text else "\n"
    tables = list(_TABLE.finditer(text))
    if len(tables) != len(rules):
        raise ValueError("Codex 使用非标准表写法，为保留其他设置已暂停写入。")
    patches, additions = [], []
    for key, (name, state) in edits.items():
        enabled = state != "off"
        index = match(key, name)
        if index >= 0 and "path" in rules[index]:
            start = tables[index].end()
            end = text.find("\n[", start) if index + 1 >= len(tables) else tables[index + 1].start()
            result = _BOOL.search(text, start, end if end != -1 else len(text))
            if not result:
                raise ValueError("无法安全更新 Codex 配置中的开关。")
            patches.append((*result.span(1), str(enabled).lower()))
            rules[index]["enabled"] = enabled
        else:
            additions.append(newline.join([
                "[[skills.config]]", "path = " + json.dumps(key, ensure_ascii=False),
                "enabled = " + str(enabled).lower(),
            ]))
            rules.append({"path": key, "enabled": enabled})
    for start, end, val in sorted(patches, reverse=True):
        text = text[:start] + val + text[end:]
    if additions:
        separator = "" if not text else newline if text.endswith("\n") else newline * 2
        text += separator + (newline * 2).join(additions) + newline
    return text


class Config:
    """One read snapshot for both state inference and safe, native patches."""

    def __init__(self, home, agent):
        self.agent = agent
        self.path = home / CONFIGS[agent]
        self.error = ""
        self.read_only = ""
        try:
            self.original = read(self.path)
            if not self.original.mode & 0o200 or not os.access(self.path.parent, os.W_OK):
                self.read_only = "个人配置或所在目录只读，请到原平台检查。"
            raw = self.original.data
            self.text = raw.decode("utf-8") if raw is not None else ("" if agent == "codex" else "{}")
            self.doc = _parse(agent, self.text)
            if agent == "codex":
                self.paths, self.names = {}, {}
                self.rules = self.doc.get("skills", {}).get("config", [])
                if len(list(_TABLE.finditer(self.text))) != len(self.rules):
                    self.read_only = "Codex 使用非标准表写法，为保留其他设置已暂停写入。"
                for index, rule in enumerate(self.rules):
                    key = rule.get("path")
                    if key:
                        self.paths[str(Path(key).resolve())] = index
                    else:
                        self.names[rule["name"].strip()] = index
            if agent == "gemini":
                self.disabled = {n.lower() for n in self.doc.get("skills", {}).get("disabled", [])}
        except (OSError, RuntimeError):
            self.error = "无法安全访问个人配置，请检查权限和目录是否为符号链接。"
        except (ValueError, TypeError, OverflowError):
            self.error = "个人配置格式异常，请在原平台检查配置后重试。"
            if agent == "codex" and tomllib is None:
                self.error = "缺少 TOML 解析器。请使用 Python 3.11+ 或安装 tomli。"

    def match(self, path, name):
        """The last matching Codex rule wins, including across selector types."""
        return max(self.paths.get(path, -1), self.names.get(name, -1))

    def render(self, edits):
        """edits maps a file (Codex) or name (Gemini/Claude) to (name, mode)."""
        if self.error or self.read_only:
            raise ValueError(self.error or self.read_only)
        try:
            doc = copy.deepcopy(self.doc)
            if self.agent == "codex":
                rules = doc.setdefault("skills", {}).setdefault("config", [])
                text = _toml_field(self.text, rules, edits, self.match)
            else:
                if self.agent == "claude":
                    key = "skillOverrides"
                    values = doc.setdefault(key, {})
                    for name, (_, state) in edits.items():
                        if state == "on":
                            values.pop(name, None)
                        else:
                            values[name] = CLAUDE_MODES[state]
                else:
                    key = "skills"
                    values = doc.setdefault(key, {})
                    wanted = {n.lower() for n in edits}
                    disabled = [n for n in values.get("disabled", []) if n.lower() not in wanted]
                    disabled.extend(n for n, (_, state) in edits.items() if state == "off")
                    values["disabled"] = disabled
                text = _json_field(self.text, key, values)
            if _parse(self.agent, text) != doc:
                _invalid()
            data = text.encode("utf-8")
        except (ValueError, TypeError, OverflowError, RuntimeError):
            raise ValueError("无法在保留其他配置的前提下完成变更，请先在原平台检查开关格式。") from None
        if len(data) > MAX_CONFIG:
            raise ValueError("变更后的配置文件过大。")
        return File(data, self.original.mode)
