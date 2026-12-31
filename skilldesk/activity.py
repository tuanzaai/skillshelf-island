"""Read-only, aggregate skill evidence. No prompts, command text or session IDs leave SQLite."""

import json
import os
import sqlite3
import time
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import Path


def _day(timestamp_ms):
    if type(timestamp_ms) not in (int, float) or timestamp_ms <= 0:
        return ""
    try:
        return datetime.fromtimestamp(timestamp_ms / 1000).date().isoformat()
    except (OSError, ValueError, OverflowError):
        return ""


def _coverage(status, note, start="", end=""):
    return {"status": status, "note": note, "from": start, "to": end}


def _indices(home, skills):
    paths = {}
    names = defaultdict(set)
    for skill in skills:
        entries = skill.get("entries", [])
        for entry in entries:
            if "claude" in entry.get("agents", []) and entry.get("scope", skill["scope"]) in (
                "user", "project"
            ):
                names[skill["name"]].add(skill["id"])
        # Match only paths seen during our scan. Never resolve a path supplied by a log.
        for path in [skill["path"], *(entry["path"] for entry in entries)]:
            path = str(path)
            if path.startswith("~/"):
                path = str(home / path[2:])
            paths[os.path.normpath(path)] = skill["id"]
    return paths, names


# The user can trigger several reads (or use several symlinks) in one turn.
# Map known paths to physical IDs *before* counting distinct turns.
_READS = """
    SELECT skill_id(json_extract(action.value, '$.path')) AS record_id,
           count(DISTINCT t.turn_id), max(t.created_at_ms)
    FROM thread_items AS t,
         json_each(t.item_json, '$.commandActions') AS action
    WHERE t.item_type = 'commandExecution'
      AND t.turn_id IS NOT NULL AND t.created_at_ms > 0
      AND t.item_json LIKE '%skill.md%'
      AND json_valid(t.item_json)
      AND json_extract(t.item_json, '$.exitCode') = 0
      AND coalesce(json_extract(t.item_json, '$.status'), 'completed') = 'completed'
      AND action.type = 'object'
      AND json_extract(action.value, '$.type') = 'read'
      AND record_id IS NOT NULL
    GROUP BY 1
"""


def _codex(home, paths, evidence):
    path = home / ".codex/thread_history_1.sqlite"
    if path.parent.is_symlink() or path.is_symlink():
        return _coverage("partial", "为避免越过指定目录，已跳过链接到其他位置的 Codex 历史索引")
    if not path.is_file():
        return _coverage("missing", "没有找到 Codex 的本地历史索引")

    def lookup(value):
        if not isinstance(value, str) or not value.lower().endswith("/skill.md"):
            return None
        if value.startswith("~/"):
            value = str(home / value[2:])
        return paths.get(os.path.normpath(value))

    # immutable avoids creating journal/SHM files in another application's data.
    # WAL-only changes are deliberately excluded and disclosed to the reader.
    uri = path.absolute().as_uri() + "?mode=ro&immutable=1"
    deadline = time.monotonic() + 4
    before = path.stat().st_mtime_ns
    with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
        db.execute("PRAGMA query_only = ON")
        db.execute("PRAGMA trusted_schema = OFF")
        db.execute("PRAGMA temp_store = MEMORY")
        db.set_progress_handler(lambda: int(time.monotonic() > deadline), 5000)
        db.create_function("skill_id", 1, lookup)
        start, end = db.execute(
            "SELECT min(created_at_ms), max(created_at_ms) FROM thread_items "
            "WHERE item_type='commandExecution'"
        ).fetchone()
        rows = db.execute(_READS).fetchall()
    if path.stat().st_mtime_ns != before:
        return _coverage("partial", "Codex 正在更新历史索引，本次已跳过。可稍后刷新")
    note = "按当前路径匹配本地索引中成功读取 SKILL.md 的对话轮次，无法确认任务是否完成"
    wal = Path(str(path) + "-wal")
    if wal.is_file() and wal.stat().st_size:
        note += "。尚未写回主索引的记录可能缺失"
    for skill_id, count, last in rows:
        if count:
            evidence[skill_id].append({
                "agent": "codex", "type": "read", "last": _day(last), "count": count,
                "note": "成功读取 SKILL.md 的轮数，同一轮多次读取只计一次",
            })
    return _coverage("ok", note, _day(start), _day(end))


def _claude(home, names, evidence):
    path = home / ".claude.json"
    if path.is_symlink():
        return _coverage("partial", "为避免越过指定目录，已跳过链接到其他位置的 Claude Code 统计")
    if not path.is_file():
        return _coverage("missing", "没有找到 Claude Code 的本地统计")
    if path.stat().st_size > 16 * 1024 * 1024:
        return _coverage("partial", "Claude Code 的统计文件过大，本次已跳过")
    config = json.loads(path.read_bytes())
    stats = config.get("skillUsage") if isinstance(config, dict) else None
    if not isinstance(stats, dict):
        return _coverage("missing", "Claude Code 未提供按技能汇总的调用次数")
    latest = ""
    ambiguous = 0
    for name, record in stats.items():
        if not isinstance(record, dict):
            continue
        count = record.get("usageCount")
        if type(count) is not int or count < 1:
            continue
        day = _day(record.get("lastUsedAt"))
        latest = max(latest, day)
        matches = names.get(name, set())
        # Claude only provides a name. Assigning this count to every copy inflates it.
        if len(matches) > 1:
            ambiguous += 1
        if len(matches) != 1:
            continue
        evidence[next(iter(matches))].append({
            "agent": "claude", "type": "invoked", "count": count, "last": day,
            "note": "Claude Code 按名称汇总的调用次数，无法确认执行结果和历史版本",
        })
    note = "按名称累计的调用记录，统计起始日期未知"
    if ambiguous:
        note += f"。{ambiguous} 个同名多副本的调用记录无法归属，未分配"
    return _coverage("ok", note, end=latest)


def read_activity(home, skills, include_activity=True):
    evidence = defaultdict(list)
    warnings = []
    coverage = {}
    if include_activity:
        paths, names = _indices(home, skills)
        sources = (("codex", "Codex", _codex, paths), ("claude", "Claude Code", _claude, names))
        for agent, title, reader, index in sources:
            try:
                coverage[agent] = reader(home, index, evidence)
            except (OSError, ValueError, sqlite3.Error, RecursionError):
                # Never expose raw parse errors, local settings, paths, or log excerpts.
                msg = f"{title} 使用统计暂时不可读，相关使用情况可能缺失"
                warnings.append(msg)
                coverage[agent] = _coverage("error", msg)
    else:
        coverage = {a: _coverage("disabled", "本次未读取使用统计") for a in ("codex", "claude")}

    usage = {}
    for skill in skills:
        entries = evidence.get(skill["id"], [])
        kind = entries[0]["type"] if entries else "unknown"
        usage[skill["id"]] = {
            "type": "mixed" if len(entries) > 1 else kind,
            "last": max((entry["last"] for entry in entries), default=""),
            "count": sum(entry["count"] for entry in entries) if entries else None,
            "evidence": entries,
        }
    return usage, coverage, warnings
