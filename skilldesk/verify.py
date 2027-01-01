"""Ask installed clients for a fresh inventory. No model turns, credentials or shell."""
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import tempfile
import time

from . import __version__
from .configio import Config

BIN_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
MAX_BYTES = 12 * 1024 * 1024
LABELS = {"codex": "Codex", "claude": "Claude Code", "gemini": "Gemini CLI"}


def locate(agent):
    # Never use the project's PATH or a binary suggested by a skill.
    if agent not in LABELS:
        raise ValueError("不支持该客户端。")
    home = Path.home()
    roots = [home / ".local/bin", home / ".npm-global/bin", home / ".bun/bin"]
    paths = [base / agent for base in roots] + [Path(d) / agent for d in BIN_PATH.split(":")]
    if agent == "codex":
        paths += [Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"),
                  Path("/Applications/Codex.app/Contents/Resources/codex"),
                  Path("/Applications/ChatGPT.app/Contents/Resources/codex")]
    return next((str(p) for p in paths if p.is_file() and os.access(p, os.X_OK)), None)


def _environment(root, tmp):
    blocked = "http://127.0.0.1:1"
    return {
        "PATH": BIN_PATH, "HOME": str(root), "CODEX_HOME": str(root / ".codex"),
        "CLAUDE_CONFIG_DIR": str(root / ".claude"), "GEMINI_CLI_HOME": str(root),
        "GEMINI_CLI_NO_UPDATE_NOTIFIER": "1", "GEMINI_TELEMETRY_ENABLED": "false",
        "TERM": "dumb", "CI": "1", "NO_COLOR": "1", "LANG": "en_US.UTF-8",
        "TMPDIR": str(tmp) + "/", "DO_NOT_TRACK": "1", "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "ANTHROPIC_BASE_URL": blocked,
        "HTTP_PROXY": blocked, "HTTPS_PROXY": blocked, "ALL_PROXY": blocked,
    }


def _personal_copy(agent, home, tmp):
    """Use the actual skill roots but only the settings required for the CLI listing."""
    config = Config(home, agent)
    if config.error:
        raise ValueError(config.error)
    target = tmp / "personal"
    roots = [".claude"] if agent == "claude" else [".gemini", ".agents"]
    for base in roots:
        (target/base).mkdir(parents=True)
        src = home/base/"skills"
        if src.is_dir():
            (target/base/"skills").symlink_to(src, target_is_directory=True)
    doc = config.doc
    if agent == "claude":
        settings = {"skillOverrides": doc.get("skillOverrides", {}), "disableAllHooks": True,
                    "permissions": {"deny": doc.get("permissions", {}).get("deny", [])}}
    else:
        settings = {"skills": {"disabled": sorted(config.disabled),
                               "enabled": doc.get("skills", {}).get("enabled", True)},
                    "admin": {"skills": {"enabled": doc.get("admin", {}).get("skills", {}).get("enabled", True)}}}
    (target/("." + agent)/"settings.json").write_text(json.dumps(settings), "utf-8")
    return target


def _control(args, cwd, env, messages, timeout=14):
    """Bound output and wall time, including for a process which never emits a newline."""
    deadline = time.monotonic() + timeout
    used = 0
    buf = bytearray()
    with subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, bufsize=0, start_new_session=True) as proc:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                for message, expected in messages:
                    proc.stdin.write((json.dumps(message) + "\n").encode())
                    if not expected:
                        continue
                    while True:
                        if time.monotonic() >= deadline:
                            raise TimeoutError()
                        if b"\n" not in buf:
                            if not selector.select(max(0, deadline - time.monotonic())):
                                raise TimeoutError()
                            chunk = os.read(proc.stdout.fileno(), 65536)
                            if not chunk:
                                raise ValueError("客户端已退出，未返回技能清单。")
                            used += len(chunk)
                            if used > MAX_BYTES:
                                raise ValueError("客户端清单过大，请缩小范围。")
                            buf.extend(chunk)
                            continue
                        line, _, buf = buf.partition(b"\n")
                        if not line.strip():
                            continue
                        reply = json.loads(line)
                        if isinstance(reply, dict) and expected(reply):
                            break
            return reply
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(1)
                except subprocess.TimeoutExpired:
                    proc.kill()


def _codex(binary, cwd, env, project):
    reply = _control([binary, "app-server", "--listen", "stdio://"], cwd, env, [
        ({"method": "initialize", "id": 1, "params": {"clientInfo": {"name": "skillshelf", "version": __version__}}},
         lambda item: item.get("id") == 1),
        ({"method": "initialized", "params": {}}, None),
        ({"method": "skills/list", "id": 2, "params": {"cwds": [str(project)], "forceReload": True}},
         lambda item: item.get("id") == 2),
    ])
    data = reply["result"]["data"][0]
    if Path(data["cwd"]).resolve() != project.resolve():
        raise ValueError("客户端返回了其他项目的清单，请重新核对。")
    return [{"name": i["name"], "enabled": i["enabled"], "path": i["path"], "scope": i["scope"]}
            for i in data["skills"]], len(data.get("errors") or [])


def _claude(binary, cwd, env):
    args = [binary, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
            "--verbose", "--strict-mcp-config", "--no-session-persistence", "--setting-sources", "user"]
    init = {"type": "control_request", "request_id": "shelf-init", "request": {"subtype": "initialize"}}
    result = _control(args, cwd, env, [(init, lambda i: i.get("type") == "control_response"
                                       and i.get("response", {}).get("request_id") == "shelf-init")])
    commands = result["response"]["response"]["commands"]
    return [{"name": c["name"], "enabled": True, "path": "", "scope": "command"} for c in commands], 0


def _gemini(binary, cwd, env):
    raw = subprocess.check_output([binary, "skills", "list", "--all"], cwd=cwd, env=env, timeout=18,
                                  stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if len(raw) > MAX_BYTES:
        raise ValueError("客户端清单过大。")
    matches = re.findall(r"(?m)^([^\s]+)\s+\[(Enabled|Disabled)\]\s*$", raw.decode("utf-8", "replace"))
    if not matches:
        raise ValueError("Gemini CLI 没有返回可识别的个人清单。")
    return [{"name": name, "enabled": state == "Enabled", "path": "", "scope": "user"}
            for name, state in matches], 0


def client_list(agent, home, project=None):
    binary = locate(agent)
    if not binary:
        raise ValueError("未找到 " + LABELS[agent] + " 客户端，当前只能确认配置。")
    try:
        with tempfile.TemporaryDirectory(prefix="skillshelf-check-") as workspace:
            tmp = Path(workspace).resolve()
            if agent == "codex":
                return _codex(binary, tmp, _environment(home, tmp), project or home)
            root = _personal_copy(agent, home, tmp)
            return (_claude if agent == "claude" else _gemini)(binary, tmp, _environment(root, tmp))
    except (TimeoutError, subprocess.TimeoutExpired):
        raise ValueError("客户端响应超时。设置保持原样，可以稍后重新核对。") from None
    except (OSError, subprocess.SubprocessError, UnicodeError, json.JSONDecodeError, KeyError, TypeError, IndexError):
        raise ValueError("客户端未返回可识别的清单，请检查版本和启动状态。") from None


def compare(agent, snapshot, records, errors=0):
    """Keep distinct same-name paths. A successful listing isn't a successful task."""
    if any(not isinstance(row.get("name"), str) or type(row.get("enabled")) is not bool
           or not isinstance(row.get("path"), str) for row in records):
        raise ValueError("客户端返回的技能格式不支持。")
    lookup = {}
    for row in records:
        key = row["name"].lower() if agent == "gemini" else row["name"]
        lookup.setdefault(key, []).append(row)
    result = []
    for item in snapshot["items"]:
        state = snapshot["states"].get(item["id"], {}).get(agent)
        if not state or item["scope"] != "user" or item["kind"] != "skill":
            continue
        name = item["name"]
        rows = lookup.get(name.lower() if agent == "gemini" else name, [])
        mode = state["state"]
        expected = mode in ("on", "manual", "name-only")
        others, matches = [], []
        for row in rows:
            if agent != "codex" or (row["scope"] == "user" and row["path"] == item["path"]):
                matches.append(row["enabled"])
            elif row["enabled"]:
                others.append({"path": row["path"], "scope": row["scope"]})
        actual = matches[0] if len(matches) == 1 else None
        if agent == "claude" and not matches and records and (mode == "off" or item.get("userInvocable")):
            actual = False
        if (mode not in ("on", "off", "manual", "name-only") or
                agent == "claude" and not item.get("userInvocable", True)):
            actual = None
        status = ("unknown" if actual is None else "different" if actual != expected else
                  "other" if others and not actual else "match")
        result.append({"id": item["id"], "name": name, "configured": mode, "visible": actual,
                       "status": status, "others": others})
    return {"agent": agent, "items": result, "errors": errors,
            "scope": {"codex": "Codex 新进程的技能清单，按完整文件路径核对。",
                      "claude": "Claude Code 在隔离目录核对个人命令是否列出。无法判断自动触发和项目设置。",
                      "gemini": "Gemini CLI 在隔离目录按名称核对个人技能，不含项目或扩展。"}[agent]}
