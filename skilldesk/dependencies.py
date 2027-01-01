"""Declared skill and executable dependencies. No command or script is invoked."""
from collections import defaultdict
import json
import os
from pathlib import Path
import re


def _names(value, command):
    pattern = r"[a-zA-Z0-9_][\w.+-]{0,99}" if command else r"[\w][\w.:+-]{0,119}"
    if isinstance(value, str):
        if value.startswith("["):
            try:
                value = json.loads(value)
            except (ValueError, RecursionError):
                value = [s.strip(" \t'\"") for s in value.strip("[]").split(",")]
        else:
            value = [value]
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(name for name in value[:64]
                              if isinstance(name, str) and re.fullmatch(pattern, name)))


def declarations(data, meta):
    requirements = meta.get("requires", data.get("requires"))
    if requirements == "":
        # Minimal YAML parser: nested inline arrays under "requires" are flat.
        requirements = meta
    if not isinstance(requirements, dict):
        return {}
    return {"requiredSkills": _names(requirements.get("skills"), False),
            "requiredTools": _names(requirements.get("bins"), True)}


def tool_status(home, items, demo=False):
    """Resolve explicit command names without starting a binary or reading PATH."""
    names = {name for x in items for name in x.get("requiredTools", [])}
    result, reasons = {}, {}
    if demo:
        return result, {name: "sample" for name in names}
    directories = [home/".local/bin", home/".npm-global/bin", home/".bun/bin", home/".cargo/bin",
                   Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path("/usr/bin"), Path("/bin")]
    for index, name in enumerate(sorted(names)):
        if index >= 500:
            reasons[name] = "limit"
            continue
        found = False
        for folder in directories:
            path = folder / name
            try:
                if path.is_file():
                    found = True
                    if os.access(path, os.X_OK):
                        result[name] = str(path)
                        break
            except (OSError, RuntimeError):
                continue
        if name not in result:
            reasons[name] = "permission" if found else "missing"
    return result, reasons


def executables(home, items, demo=False):
    return tool_status(home, items, demo)[0]


def impacts(items, states, changes):
    """Report references affected by the draft, without adding implicit writes."""
    users = [x for x in items if x["scope"] == "user" and x["kind"] == "skill"]
    planned = {(c["agent"], c["id"]): c["state"] for c in changes}
    warnings = []
    for agent in sorted({c["agent"] for c in changes}):
        by_name, concerned = defaultdict(list), defaultdict(set)
        after, changed = {}, set()
        for x in users:
            status = states.get(x["id"], {}).get(agent)
            if status:
                by_name[x["name"]].append(x)
                after[x["id"]] = planned.get((agent, x["id"]), status["state"])
                if (agent, x["id"]) in planned:
                    changed.add(x["name"])
        for x in users:
            if after.get(x["id"]) not in ("on", "manual", "name-only"):
                continue
            for name in x.get("requiredSkills", []):
                if name not in changed and (agent, x["id"]) not in planned:
                    continue
                if not any(after[y["id"]] in ("on", "manual", "name-only") for y in by_name[name]):
                    concerned[name].add(x["name"])
        for name, affected in sorted(concerned.items()):
            candidates = by_name[name]
            warnings.append({"agent": agent, "dependency": name, "users": sorted(affected),
                             "reason": "未找到个人入口" if not candidates else "已关闭或状态待核对"})
    return warnings
