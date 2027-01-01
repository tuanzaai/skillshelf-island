"""Read-only, aggregate skill evidence. No prompts, command text or session IDs leave SQLite."""

import json
import os
import sqlite3
import time
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import Path

from .discovery import _private
from .eval_inputs import _directory, eligible_name


MAX_REFERENCE_PATHS = 24000


def _day(timestamp_ms):
    if type(timestamp_ms) not in (int, float) or timestamp_ms <= 0:
        return ""
    try:
        return datetime.fromtimestamp(timestamp_ms / 1000).date().isoformat()
    except (OSError, ValueError, OverflowError):
        return ""


def _coverage(status, note, start="", end=""):
    return {"status": status, "note": note, "from": start, "to": end}


def _claude_names(skills):
    names = defaultdict(set)
    for skill in skills:
        for entry in skill.get("entries", []):
            if "claude" in entry.get("agents", []) and entry.get("scope", skill["scope"]) in (
                "user", "project"
            ):
                names[skill["name"]].add(skill["id"])
    return names


def _reference_names(base):
    """Use the evaluation file rules, but track truncation and inspect metadata only."""
    names, partial = [], False
    for subdir in ("references", "templates"):
        folder = base / subdir
        try:
            # Avoid opening all ancestor directories for skills with no attachments.
            folder.lstat()
            with _directory(folder) as fd, os.scandir(fd) as entries:
                for index, entry in enumerate(entries):
                    if index == 64:
                        partial = True
                        break
                    name = entry.name
                    if (eligible_name(name) and not _private(folder / name) and entry.is_file(follow_symlinks=False)
                            and entry.stat(follow_symlinks=False).st_nlink == 1):
                        names.append(subdir + "/" + name)
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            partial = True
    return names, partial


def _known_files(home, skills):
    """Only inspect paths provided by the inventory. Never follow a history path."""
    bodies, roots = {}, {}
    for skill in skills:
        ident = skill["id"]
        for value in [skill["path"], *(e["path"] for e in skill.get("entries", []))]:
            value = str(value)
            path = home / value[2:] if value.startswith("~/") else Path(value)
            if not path.is_absolute():
                continue
            # Two different manifests in a directory cannot own the same references.
            if roots.setdefault(path.parent, ident) != ident:
                roots[path.parent] = None
            if path.name.casefold() == "skill.md":
                if bodies.setdefault(path, ident) != ident:
                    bodies[path] = None
    files = {str(p): (i, None) for p, i in bodies.items() if i}

    # A directory alias shares the physical skill's files. A link to SKILL.md
    # alone does not make the files next to the link part of that skill.
    physical = {s["id"]: Path(s["path"]).parent for s in skills}
    cache = {}
    left = MAX_REFERENCE_PATHS
    trimmed = False
    for root, ident in roots.items():
        if not ident:
            continue
        base = physical[ident]
        try:
            if roots.get(base) != ident or root.resolve(strict=True) != base:
                continue
            if base not in cache:
                cache[base], partial = _reference_names(base)
                trimmed |= partial
            for name in cache[base]:
                if not left:
                    return files, True
                files[str(root / name)] = (ident, name)
                left -= 1
        except (OSError, RuntimeError):
            continue
    return files, trimmed


# Grouping the allowlist by key lets SQLite build its own path lookup index.
# Cross joins keep the command scan outermost. Collapse ./ and doubled slashes
# but never traverse .. (a parent could be a symlink). Only relative names
# from the inventory are returned, never a path or identifier from a log.
_VALID_TIME = "typeof(created_at_ms) IN ('integer','real') AND created_at_ms > 0 AND created_at_ms < 253402300800000"
_READS = """
    WITH known AS (
        SELECT key AS path, json_extract(value, '$[0]') AS skill,
               json_extract(value, '$[1]') AS reference
        FROM json_each(:files) GROUP BY key
    ), reads AS (
        SELECT {thread} AS thread, t.turn_id, t.created_at_ms,
               replace(replace(json_extract(action.value, '$.path'), '/./', '/'), '//', '/') AS path
        FROM thread_items AS t CROSS JOIN json_each(t.item_json, '$.commandActions') AS action
        WHERE t.item_type = 'commandExecution' AND {valid_time}
          AND length(trim(t.turn_id)) > 0
          AND instr(t.item_json, '"read"') > 0
          AND (t.item_json LIKE '%skill.md%' OR instr(t.item_json, 'references') > 0
               OR instr(t.item_json, 'templates') > 0)
          AND json_valid(t.item_json)
          AND json_type(t.item_json, '$.commandActions') = 'array'
          AND json_type(t.item_json, '$.exitCode') = 'integer'
          AND json_extract(t.item_json, '$.exitCode') = 0
          AND (json_type(t.item_json, '$.status') IS NULL
               OR json_extract(t.item_json, '$.status') = 'completed')
          AND action.type = 'object'
          AND json_extract(action.value, '$.type') = 'read'
          AND json_type(action.value, '$.path') = 'text'
    ), files_by_turn AS (
        SELECT k.skill, k.reference, r.thread, r.turn_id, max(r.created_at_ms) AS last
        FROM reads AS r CROSS JOIN known AS k
        ON k.path = CASE WHEN substr(r.path, 1, 2) = '~/' THEN :home || substr(r.path, 2) ELSE r.path END
        GROUP BY k.skill, k.reference, r.thread, r.turn_id
    ), turns AS (
        SELECT skill, max(reference IS NULL) AS body, max(reference IS NOT NULL) AS ref, max(last) AS last
        FROM files_by_turn GROUP BY skill, thread, turn_id
    )
    SELECT skill, NULL, count(*), sum(body), sum(ref), sum(body * ref), max(last)
    FROM turns GROUP BY skill
    UNION ALL
    SELECT skill, reference, count(*), NULL, NULL, NULL, max(last)
    FROM files_by_turn WHERE reference IS NOT NULL GROUP BY skill, reference
    ORDER BY 7 DESC, 2
"""


def _codex(home, skills, evidence):
    path = home / ".codex/thread_history_1.sqlite"
    if path.parent.is_symlink() or path.is_symlink():
        return _coverage("partial", "为避免越过指定目录，已跳过链接到其他位置的 Codex 历史索引")
    if not path.is_file():
        return _coverage("missing", "没有找到 Codex 的本地历史索引")

    files, trimmed = _known_files(home, skills)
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
        threads = db.execute("SELECT 1 FROM pragma_table_info('thread_items') WHERE name='thread_id'").fetchone()
        query = _READS.format(valid_time=_VALID_TIME, thread="t.thread_id" if threads else "NULL")
        start, end = db.execute(
            "SELECT min(created_at_ms), max(created_at_ms) FROM thread_items "
            "WHERE item_type='commandExecution' AND " + _VALID_TIME
        ).fetchone()
        rows = db.execute(query, {"home": str(home), "files": json.dumps(files)}).fetchall()
    if path.stat().st_mtime_ns != before:
        return _coverage("partial", "Codex 正在更新历史索引，本次已跳过。可稍后刷新")
    note = ("按当前路径统计正文和参考资料的成功读取轮次。仅匹配 references、templates 一级 Markdown 和 TXT。"
            "索引可能不连续，读取无法确认任务完成")
    if not start:
        note += "。未找到可用的命令日期"
    if trimmed:
        note += "。部分资料目录无法核对或超出清单上限"
    wal = Path(str(path) + "-wal")
    pending = wal.is_file() and wal.stat().st_size > 0
    if pending:
        note += "。尚未写回主索引的记录可能缺失"
    details = defaultdict(list)
    for skill_id, name, count, body, refs, both, last in rows:
        if name is not None:
            details[skill_id].append({"path": name, "count": count, "last": _day(last)})
        else:
            evidence[skill_id].append({
                "agent": "codex", "type": "read", "last": _day(last), "count": count,
                "bodyTurns": body, "referenceTurns": refs, "bothTurns": both,
                "references": details[skill_id],
                "note": "正文和资料分别按轮去重，同轮读过两者的记录只计入合计一次",
            })
    return _coverage("partial" if trimmed or pending or not start else "ok", note, _day(start), _day(end))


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
        sources = (("codex", "Codex", _codex, skills),
                   ("claude", "Claude Code", _claude, _claude_names(skills)))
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
