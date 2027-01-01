"""Isolated end-to-end evidence benchmark. Run python3 -B -m tests.lifecycle_scale.

Durations cover Catalog requests only. Measure UTF-8 JSON encoding separately,
without HTTP compression, renderer time or fixture setup. No agent is launched.
"""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from statistics import median
from tempfile import TemporaryDirectory
import time

from skilldesk.catalog import Catalog
from skilldesk.eval_inputs import preview
from skilldesk.evaluation import Evaluations


PRIVATE = "DO_NOT_RETURN_FROM_ACTIVITY_"


def make_fixture(home, count, noise=0):
    """One shared installation per name, plus one independent same-name copy."""
    shared = home / ".agents/skills"
    codex = home / ".codex/skills"
    claude = home / ".claude/skills"
    for root in (shared, codex, claude):
        root.mkdir(parents=True)
    project = home / "Projects/Shop"
    (project / ".git").mkdir(parents=True)
    now = int(time.time() * 1000)
    db = home / ".codex/thread_history_1.sqlite"
    stats = {}
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE thread_items(thread_id, item_type, turn_id, created_at_ms, item_json)")

        def event(turn, paths, status="completed", action="read", item_type="commandExecution",
                  thread="THREAD"):
            data = {"exitCode": int(status != "completed"), "status": status,
                    "commandActions": [{"type": action, "path": str(p)} for p in paths],
                    "aggregatedOutput": PRIVATE + "OUTPUT", "command": PRIVATE + "COMMAND"}
            conn.execute("INSERT INTO thread_items VALUES (?, ?, ?, ?, ?)",
                         (PRIVATE + thread, item_type, PRIVATE + turn, now, json.dumps(data)))

        for i in range(count):
            duplicate = i == count - 1
            name = f"scale-{0 if duplicate else i:04d}"
            folder = (project / ".claude/skills" if duplicate else shared) / name
            (folder / "references").mkdir(parents=True)
            entry = folder / "SKILL.md"
            ref = folder / "references/product.md"
            entry.write_text(f"---\nname: {name}\ndescription: Review shop {i:04d}\n---\n"
                             f"Review [product](references/product.md).\n{PRIVATE}BODY\n", "utf-8")
            ref.write_text(PRIVATE + "REFERENCE", "utf-8")
            if duplicate:
                continue
            stats[name] = {"usageCount": 3, "lastUsedAt": now}
            alternate = f"~/.agents/skills/{name}"
            if i % 3 == 0:
                for root in (codex, claude):
                    (root / name).symlink_to(folder, target_is_directory=True)
                alternate = f"~/.codex/skills/{name}"
            # A reads both via multiple paths, B reads the entry. In a different
            # conversation A reads only the reference, deliberately reusing turn_id.
            # Invalid, unrelated and failed records must never contribute.
            event(name + "A", [entry, ref, ref])
            event(name + "A", [alternate + "/SKILL.md", alternate + "/references/product.md"])
            event(name + "B", [entry])
            event(name + "A", [ref], thread="SECOND_THREAD")
            event(name + "D", [entry, ref], status="failed")
            event(name + "E", [entry, ref], action="search")
            event(name + "F", [entry, ref], item_type="agentMessage")
            event(name + "G", [home / PRIVATE / name / "SKILL.md"])
        if noise:
            # Unknown documents may be mentioned in ordinary work. No file is created or opened.
            unrelated = json.dumps({"exitCode": 0, "status": "completed",
                                    "commandActions": [{"type": "read", "path": PRIVATE + "unrelated.md"}],
                                    "aggregatedOutput": PRIVATE + "x" * 620})
            conn.executemany("INSERT INTO thread_items VALUES (?, ?, ?, ?, ?)",
                             ((PRIVATE + "OTHER", "commandExecution", PRIVATE + str(i), now, unrelated)
                              for i in range(noise)))
        conn.commit()
        rows = conn.execute("SELECT count(*) FROM thread_items").fetchone()[0]
    settings = home / ".claude.json"
    settings.write_text(json.dumps({"skillUsage": stats, "ignored": PRIVATE + "SETTINGS"}), "utf-8")
    return db, settings, rows


def fingerprint(files):
    return [(f.stat().st_mtime_ns, hashlib.sha256(f.read_bytes()).digest()) for f in files]


def measure(catalog, action, rounds, **params):
    times, cpu = [], []
    for _ in range(rounds):
        start = time.perf_counter()
        work = time.process_time()
        response = catalog.request(action, params)
        cpu.append(1000 * (time.process_time() - work))
        times.append(1000 * (time.perf_counter() - start))
    start = time.perf_counter()
    payload = json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode()
    encode_ms = 1000 * (time.perf_counter() - start)
    if PRIVATE.encode() in payload:
        raise AssertionError(f"{action} exposed private source data")
    print(f"{action}: median of {rounds} = {median(times):.2f} ms wall, {median(cpu):.2f} ms CPU, "
          f"{len(payload):,} bytes, JSON encoding {encode_ms:.1f} ms")
    return response


def check_usage(snap, count, baseline):
    assert len(snap["items"]) == count
    for host in ("codex", "claude"):
        assert snap["coverage"][host]["status"] == "ok", snap["coverage"][host]
    for item in snap["items"]:
        i = int(item["name"].split("-")[1])
        duplicate = item["scope"] == "project"
        expected = {} if duplicate else {"codex": 2 if baseline else 3}
        if i and i % 3 == 0:
            expected["claude"] = 3
        usage = snap["usage"][item["id"]]
        actual = {e["agent"]: e["count"] for e in usage["evidence"]}
        assert actual == expected, (item["name"], item["scope"], actual, expected)
        assert len(item["entries"]) == (3 if i % 3 == 0 and not duplicate else 1)
        if not baseline and not duplicate:
            read = next(e for e in usage["evidence"] if e["agent"] == "codex")
            assert (read["bodyTurns"], read["referenceTurns"], read["bothTurns"]) == (2, 2, 1)
    assert sum(item["scope"] == "project" for item in snap["items"]) == 1


def check_queue(catalog, snap, rounds):
    # Build normal report envelopes with fake answers. No connection, account or model.
    coordinator = Evaluations(catalog)
    local = {"models": [{"name": "fixture", "effort": "low"}], "version": "offline"}
    keys = [x["id"] for x in snap["items"] if x["scope"] == "user"][:24]
    report_ids = {}
    for key in keys:
        plan = preview(catalog, {"skillId": key, "mode": "attached", "model": "fixture",
                                 "cases": [{"prompt": PRIVATE + "PROMPT"}]}, local)
        report = coordinator.record_for(plan)
        report.update(state="completed", finished=report["started"], step="", error="")
        case = report["cases"][0]
        case.update(comparable=True, review="same", note=PRIVATE + "NOTE")
        for side in ("baseline", "withSkill"):
            case[side].update(state="done", submitted=True, isolated=True, verified=True,
                              thread=PRIVATE + side, model="fixture", loaded=side == "withSkill",
                              usage={"inputTokens": 9, "outputTokens": 3, "totalTokens": 12},
                              answer=PRIVATE + "ANSWER")
        coordinator.reports.begin(report, plan)
        report_ids[key] = report["id"]
    records = sorted(coordinator.reports.path.glob("*.json"))
    protected = records + [coordinator.reports.inputs_path(report_ids[key]) for key in keys]
    before = fingerprint(protected)
    print(f"{len(records)} synthetic evaluation reports")
    duplicates = {x["id"] for x in snap["items"] if x["name"] == "scale-0000"}
    assert len(duplicates) == 2
    for repeats in (1, rounds):
        rows = measure(catalog, "lifecycle", repeats)["byId"]
        assert set(rows) == set(snap["usage"])
        for key, row in rows.items():
            assert row["reportId"] == row["actionReportId"] == report_ids.get(key, "")
            assert row["tokens"] == (24 if key in keys else None)
            assert row["receipts"] == row["tasks"] == (2 if key in keys else 0)
            assert row["status"] == ("current" if key in keys else "unknown")
            if key in duplicates:
                # A one-question result needs a retest. Its peer must still be available.
                assert row["otherId"] in duplicates - {key}
                assert row["category"] == ("retest" if key in report_ids else "duplicate")
            assert row["category"] != "keep"  # A read or one comparison does not prove utility.
    assert fingerprint(protected) == before


def run(count, rounds, baseline, noise):
    with TemporaryDirectory(prefix="shelf-scale-") as folder:
        home = Path(folder).resolve() / "home"
        db, settings, rows = make_fixture(home, count, noise)
        print(f"{count:,} physical skills, {rows:,} synthetic index rows ({db.stat().st_size:,} bytes)")
        before = fingerprint((db, settings))
        catalog = Catalog(home, home / "test-data", read_only=True)
        snap = measure(catalog, "library", 1)
        check_usage(snap, count, baseline)
        measure(catalog, "library", rounds)
        measure(catalog, "sync", rounds)
        refreshed = measure(catalog, "refresh", rounds)
        check_usage(refreshed, count, baseline)
        if not baseline:
            check_queue(catalog, refreshed, rounds)
        assert fingerprint((db, settings)) == before
        assert not list(db.parent.glob(db.name + "-*"))
        print("PASS: physical path attribution, cross-client counts, hidden payloads, unchanged index and stats")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skills", type=int, default=1000)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--noise", type=int, default=0, help="Additional unrelated document reads")
    parser.add_argument("--baseline", action="store_true", help="Test 1.4.0 body-only accounting")
    args = parser.parse_args()
    if not __debug__ or not 6 <= args.skills <= 4000 or args.rounds < 1 or not 0 <= args.noise <= 200000:
        parser.error("Use 6–4000 skills, 0–200000 extra reads, at least one round and Python without -O.")
    run(args.skills, args.rounds, args.baseline, args.noise)
