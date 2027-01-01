"""Check literal skill resource references by path. No script, shell or link target is run."""
import os
from pathlib import Path
import re
import stat
from urllib.parse import unquote

from .discovery import _private, _USER_ROOTS

# Limit both CPU and filesystem work on downloaded manuscripts. Skip interpolation,
# output examples, remote URLs and arbitrary paths outside known skill directories.
MAX_TEXT = 256 * 1024
MAX_LINE = 8192
MAX_REFERENCES = 192
MAX_FAILURES = 12
FOLDERS = ("scripts", "references", "assets", "templates", "playbooks")
_ROOTS = "|".join(re.escape(s) for s in _USER_ROOTS if " " not in s)
_PREFIX = re.compile(
    r"(?<![\w./@%$}{\\-])(?P<root>(?:~|\$HOME|\$\{HOME\})/(?:"
    + _ROOTS + r")/[\w.-]{1,100}/|(?:\./|\$\{CLAUDE_SKILL_DIR\}/)?)"
    r"(?P<folder>scripts|references|assets|templates|playbooks)(?=/|[\s)\x60'\"，。]|$)", re.I)
_FILE = re.compile(r"(?:/[\w.+%~-]{1,140}){1,8}")
_DIRECT = re.compile(r"^\s*(?:[\x60$>]\s*)?$")
_SECRET = re.compile(r"(?i)(?:^|/)(?:\.|.*\.(?:key|pem|p12|pfx|env|kdbx)$)|"
                     r"(?:sk-|github_pat_|gh[pousr]_)[\w-]{12,}|(?:secret|api[_-]?key|token)[=_-][\w-]{8,}")
_WRITE = re.compile(r"(?:^|\s)(?:--out(?:put)?|-o|mkdir|touch|>|>>|cp|mv)\s+$")
_EXAMPLE = re.compile(
    r"(?i)\b(?:examples?|e\.g\.|optional|placeholder|generated directory|generated skill)\b|"
    r"示例|例如|举例|占位|可选|[└├]──|\\\x60|(?:copy|write|save) .{0,130}\b(?:to|into)\b|"
    r"(?:另存为|保存到|写入到|输出到)|\bskill['’]s\s+\x60")


def _references(lines, home):
    """Yield only literal input references, preserving the first source line."""
    for line_no, raw in enumerate(lines, 1):
        if len(raw) > MAX_LINE:
            continue
        lower = raw.lower()
        if not any(f in lower for f in FOLDERS):
            continue
        line = raw.replace(str(home) + "/", "~/")
        if _EXAMPLE.search(line):
            continue
        for start in _PREFIX.finditer(line):
            prefix = line[:start.start()]
            if _WRITE.search(prefix) or "://" in prefix.rsplit(" ", 1)[-1].rsplit("`", 1)[-1]:
                continue
            root, folder = start.group("root", "folder")
            absolute = root.startswith(("~/", "$HOME/", "${HOME}/"))
            # A directory name on its own is often an example, not a requirement.
            m = _FILE.match(line, start.end())
            if not m and (not absolute or line[start.end():].startswith("/")):
                continue
            tail = m[0].rstrip(".") if m else ""
            end = m.end() if m else start.end()
            if line[end:end+1] in ("/", "*", "{", "}", "$", "<", "\\", "[", "="):
                continue
            # Accept escaped spaces in Markdown links. Never decode separators.
            if "%" in tail:
                if re.search(r"%(?:2f|5c|00)", tail, re.I):
                    continue
                tail = unquote(tail)
                if not re.fullmatch(r"[/\w. +~-]+", tail):
                    continue
            relative = folder + tail
            if tail and not Path(tail).suffix:
                continue
            if not tail and not re.search(r"(?:\bcd\s+|\x60)$", prefix):
                continue
            if _SECRET.search(relative) or _private(Path(relative)):
                continue
            if absolute:
                anchor = root.split("/", 1)[1]
                if _SECRET.search(anchor.rstrip("/").split("/")[-1]) or ".." in Path(anchor).parts or _private(Path(anchor)):
                    continue
                reference = "~/" + anchor + relative
            else:
                reference = relative
            direct = (folder == "scripts" and bool(tail) and bool(_DIRECT.fullmatch(prefix))
                      and not prefix.rstrip().endswith("`") and not raw.strip().startswith(("-", "*")))
            yield reference, relative, line_no, direct


def _status(base, relative, direct=False):
    """Stat regular files only. Do not chase intermediate resource links."""
    parts = Path(relative).parts
    if not parts or ".." in parts or Path(relative).is_absolute():
        return "unsafe"
    current = base
    try:
        for component in parts:
            current = current / component
            st = current.lstat()
            if stat.S_ISLNK(st.st_mode):
                return "link"
        want_directory = parts[-1] in FOLDERS
        if not (stat.S_ISDIR(st.st_mode) if want_directory else stat.S_ISREG(st.st_mode)):
            return "type"
        if not (st.st_mode & 0o444) or not os.access(current, os.R_OK):
            return "access"
        if (direct or want_directory) and (not (st.st_mode & 0o111) or not os.access(current, os.X_OK)):
            return "access" if want_directory else "execute"
    except (FileNotFoundError, NotADirectoryError):
        return "missing"
    except (PermissionError, OSError, ValueError, RuntimeError):
        return "access"
    return "ok"


def inspect_resources(path, text, home, budget):
    """Return line numbers and relative paths only, never excerpts from instructions."""
    seen, direct_checked, issues = set(), set(), []
    lines = text[:MAX_TEXT].splitlines()
    trimmed = len(text) > MAX_TEXT or any(len(line) > MAX_LINE for line in lines)
    if len(text) > MAX_TEXT and lines:
        lines.pop()  # A truncated path must never be reported as a missing file.
    for ref, rel, line, direct in _references(lines, home):
        if ref in seen and (not direct or ref in direct_checked):
            continue
        if len(seen) >= MAX_REFERENCES or not budget[0] or len(issues) >= MAX_FAILURES:
            trimmed = True
            break
        budget[0] -= 1
        if direct:
            direct_checked.add(ref)
        absolute = ref.startswith("~/")
        base = home if absolute else path.parent
        value = ref[2:] if absolute else rel
        state = _status(base, value, direct)
        if ref in seen and (state != "execute" or any(e["evidence"] == ref for e in issues)):
            continue
        seen.add(ref)
        if state == "ok":
            continue
        script = rel.startswith("scripts/")
        entry = {"line": line, "evidence": ref, "level": "problem", "category": "resource"}
        if state == "missing":
            if absolute and _status(path.parent, rel) == "ok":
                entry.update(code="moved", title="引用路径已失效", found=str(path.parent / rel),
                             hint="同一份技能内找到了对应资源。核对原文中的固定路径，改用技能目录下的相对路径后再体检。")
            elif script:
                entry.update(code="script", title="找不到引用的脚本",
                             hint="核对文件名和目录。若脚本未随技能安装，请从可信来源补齐，再重新体检。")
            else:
                entry.update(code="resource", title="找不到引用的资源" if "/" in rel else "找不到引用目录",
                             level="review" if "/" in rel else "problem",
                             hint="核对原文路径，确认文件是否应随技能提供，或仅为示例、运行后生成的文件。")
        elif state == "execute":
            entry.update(code="execute", category="access", title="脚本无法直接执行",
                         hint="原文直接运行这个文件。请核对执行权限或使用合适的解释器，先确认脚本来源可信。")
        elif state == "access":
            entry.update(code="access", category="access", title="资源无法读取",
                         hint="检查文件的读取权限和上级目录的访问权限。体检进程和客户端的权限可能不同。")
        elif state == "type":
            entry.update(code="type", title="资源类型与引用不符", hint="核对这里需要的是文件还是目录。")
        else:
            entry.update(code="link", level="review", title="资源路径经过链接",
                         hint="为避免访问范围外的文件，未继续跟随链接。请核对链接的实际位置和访问权限。")
        issues.append(entry)
    return {"references": len(seen), "partial": trimmed}, issues
