"""Confirmed A/B evaluations. No staging of real switches and no automatic replays."""
from contextlib import contextmanager
from copy import deepcopy
import fcntl
from itertools import islice
import json
import os
import re
import secrets
import threading
import time

from .catalog import atomic_json, now
from .codex_eval import BASE, GUIDANCE, Codex, Failure, Stopped, LIMITS, inputs, reader_spec
from .eval_inputs import source, preview, digest, text
from .maintenance import Copies, PAIR, PROPOSAL
from .scan import _small_read

ACTIVE = {"running", "stopping"}
RESUMABLE = {"failed", "stopped", "interrupted"}
SIDES = ("baseline", "withSkill")
PROTOCOL = "isolated-text-v1"
INTERRUPTED = "上次运行已中断。只保留已收到的结果，未自动续跑。"
RUN_ID = re.compile(r"[0-9]{19}-[a-f0-9]{12}")
VALID_REVIEWS = ("better", "same", "worse", "invalid", "")
EXPIRED = "预览已失效，请重新检查连接或生成预览。"


def _jobs(cases):
    # Alternate order to reduce time/order effects, including after an interruption.
    return [(i, side) for i in range(len(cases)) for side in (SIDES if i % 2 == 0 else SIDES[::-1])]


def _turn(plan, index, side):
    """Use exactly the same material and delivery mode for preview and execution."""
    if "pair" in plan and side == "withSkill":
        return {**plan, "material": plan["alternatives"][index],
                "files": plan["pair"]["variants"][index]["files"]}, True
    return plan, side == "withSkill" or "pair" in plan


def _packet(plan):
    rows = []
    for index, side in plan.get("jobs") or _jobs(plan["cases"]):
        turn, supply = _turn(plan, index, side)
        spec = reader_spec(turn) if supply and turn["mode"] == "optional" else None
        rows.append({"index": index, "side": side,
                     "text": inputs(plan["cases"][index], supply, turn)[0]["text"],
                     "files": turn["files"] if supply else [], "toolSpec": spec,
                     "tool": spec["description"] if spec else "", "material": turn["material"] if spec else ""})
    return {"inputs": rows, "common": plan["common"]}


def _input_digest(report, packet):
    # The mutable verdicts and receipts are deliberately outside this binding.
    fields = ("id", "protocol", "skill", "files", "fingerprints", "digest", "mode", "tasks",
              "version", "model", "provider", "effort", "pair", "proposal")
    identity = {k: report.get(k) for k in fields}
    identity["prompts"] = [case["prompt"] for case in report["cases"]]
    return digest(json.dumps([identity, packet], ensure_ascii=False, sort_keys=True))


def _remaining(report):
    if report["state"] not in RESUMABLE or report.get("proposal"):
        return []
    # A missing receipt is NOT evidence that a turn never started.
    return [(i, side) for i, side in _jobs(report["cases"])
            if report["cases"][i][side] == {"state": "skipped"}]


def valid_usage(usage):
    """Shared by history, the maintenance guide and the queue. Match JS safe integers."""
    fields = ("inputTokens", "outputTokens", "totalTokens", "cachedInputTokens", "reasoningOutputTokens")
    if not isinstance(usage, dict) or not any(k in usage for k in fields[:3]):
        return False
    if any(type(usage[k]) is not int or not 0 <= usage[k] < 2**53 for k in fields if k in usage):
        return False
    total = usage.get("totalTokens", 2**53 - 1)
    return (usage.get("cachedInputTokens", 0) <= usage.get("inputTokens", total) <= total
            and usage.get("reasoningOutputTokens", 0) <= usage.get("outputTokens", total) <= total)


def _brief(report):
    if not report:
        return None
    runs = [c[k] for c in report["cases"] for k in SIDES if c[k]["state"] != "omitted"]
    link = report.get("pair") or report.get("proposal") or {}
    covered = []
    if "pair" in report:
        for variant, case in zip(link["variants"], report["cases"]):
            if case["comparable"]:
                totals = [run["usage"].get("totalTokens") if run["state"] == "done"
                          and valid_usage(run.get("usage")) else None for run in (case[side] for side in SIDES)]
                covered.append({"index": variant["index"], "review": case.get("review"), "totals": totals})
    return {"id": report["id"], "state": report["state"], "skill": report["skill"]["name"],
            "kind": "pair" if "pair" in report else "proposal" if "proposal" in report else "standard",
            "copyId": link.get("id"), "revision": link.get("revision"), "copyVersion": link.get("version"),
            "covered": covered,
            "skillId": report["skill"]["id"], "model": report["model"], "started": report["started"],
            "mode": report["mode"], "done": sum(r["state"] == "done" for r in runs), "tasks": len(runs),
            "submitted": sum(r.get("submitted") is True or r["state"] == "done" for r in runs),
            "remaining": len(_remaining(report)),
            "step": report["step"], "error": report.get("error", ""),
            "reviewed": sum(bool(c.get("review")) for c in report["cases"]),
            "comparable": sum(c["comparable"] for c in report["cases"])}


def _compare(case, pair=False):
    a, b = (case[k] for k in SIDES)
    if any(x["state"] != "done" for x in (a, b)):
        return
    if (a.get("thread") == b.get("thread") or a.get("model") != b.get("model")
            or bool(a.get("loaded")) != pair):
        case["reason"] = "会话或模型条件不一致"
    elif not b.get("loaded"):
        case["reason"] = "模型未读取本次提供的技能，只能判断是否触发"
    elif not all(x.get("verified") and x.get("isolated") for x in (a, b)):
        case["reason"] = "输入或隔离证据不完整"
    else:
        case["comparable"] = True


def _finish(report, state, reason):
    report.update(state=state, error=reason, finished=now(), step="")
    for case in report["cases"]:
        for k in SIDES:
            out = case[k]
            if out["state"] == "queued":
                out["state"] = "skipped"
            elif out["state"] == "running":
                out["state"] = state
                out["error"] = reason


def _normalize(report):
    # Only call while holding the directory lock. There cannot be a live writer.
    if report["state"] in ACTIVE:
        _finish(report, "interrupted", INTERRUPTED)
    return report


class Reports:
    """Private files outside the project. A directory lock covers all app instances."""
    def __init__(self, directory):
        self.path = directory / "evaluations"

    def path_for(self, key):
        if not isinstance(key, str) or not RUN_ID.fullmatch(key):
            raise ValueError("评测记录标识无效。")
        if self.path.is_symlink() or self.path.parent.is_symlink():
            raise ValueError("评测目录是链接，请先核对本机存储位置。")
        return self.path / (key + ".json")

    @contextmanager
    def exclusive(self):
        self.path.mkdir(mode=0o700, exist_ok=True, parents=True)
        if self.path.is_symlink() or self.path.parent.is_symlink():
            raise ValueError("评测目录是链接，已停止写入。")
        folder = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("其他窗口有评测正在进行。请先完成或停止该次评测。") from None
            yield
        finally:
            os.close(folder)

    def save(self, report):
        atomic_json(self.path_for(report["id"]), report)

    def inputs_path(self, key):
        path = self.path_for(key)
        folder = self.path / "inputs"
        if folder.is_symlink():
            raise ValueError("输入快照目录不支持链接。")
        return folder / path.name

    def expects_inputs(self, report):
        # A damaged modern snapshot must not silently fall back to a legacy reconstruction.
        return ("inputDigest" in report or "fingerprints" in report or
                self.inputs_path(report["id"]).exists())

    def read_inputs(self, report):
        try:
            raw, info = _small_read(self.inputs_path(report["id"]), 2 * 1024 * 1024)
            packet = json.loads(raw)
            if info.st_nlink != 1 or not info.st_mode & 0o444 or _input_digest(report, packet) != report["inputDigest"]:
                raise ValueError()
            return packet
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            raise ValueError("首次输入快照缺失或已变化，无法核对当时的材料。") from None

    def begin(self, report, plan):
        if "resumeId" in plan:
            self.save(report)
            return
        path = self.inputs_path(report["id"])
        packet = _packet(plan)
        report["inputDigest"] = _input_digest(report, packet)
        atomic_json(path, packet)
        try:
            self.save(report)
        except (ValueError, OSError):
            path.unlink(missing_ok=True)
            raise

    def read(self, key, check=True):
        path = self.path_for(key)
        try:
            obj = json.loads(_small_read(path, 8 * 1024 * 1024)[0])
            if not isinstance(obj, dict) or obj.get("id") != key or obj.get("schema") != 1:
                raise ValueError()
            _brief(obj)
        except (KeyError, TypeError, AttributeError, ValueError, OSError, RecursionError):
            raise ValueError("无法读取这份本机评测记录。") from None
        if check and obj["state"] in ACTIVE:
            # A relaunch must never replay work. Confirm there is no live writer first.
            try:
                with self.exclusive():
                    obj = _normalize(self.read(key, False))
            except ValueError:
                pass
        return obj

    def resume_snapshot(self, key):
        # Caller holds exclusive(). Hash before deriving the orphan's display time.
        obj = self.read(key, False)
        revision = digest(json.dumps(obj, sort_keys=True, ensure_ascii=False))
        return _normalize(obj), revision

    def latest(self):
        """Surface a resumed older run without reordering the paginated history."""
        if not self.path.is_dir() or self.path.is_symlink() or self.path.parent.is_symlink():
            return None
        files = []
        for path in self.path.glob("*.json"):
            if RUN_ID.fullmatch(path.stem):
                try:
                    files.append((path.lstat().st_mtime_ns, path.stem))
                except OSError:
                    continue
        latest, started = None, 0
        for changed, key in sorted(files, reverse=True):
            if changed < started:
                break
            try:
                report = self.read(key)
                timestamp = max(int(key[:19]), int(report.get("resumedAt", 0)))
            except (ValueError, TypeError):
                continue
            if report["state"] in ACTIVE:
                return _brief(report)
            if timestamp > started:
                latest, started = _brief(report), timestamp
        return latest

    def iter_reports(self, before=None, copy_id=None):
        """Scan newest first. Evidence searches are independent of history page size."""
        if before is not None and (not isinstance(before, str) or not RUN_ID.fullmatch(before)):
            raise ValueError("历史记录分页标识无效。")
        if not self.path.is_dir() or self.path.is_symlink() or self.path.parent.is_symlink():
            return
        for key in sorted((p.stem for p in self.path.glob("*.json") if RUN_ID.fullmatch(p.stem)), reverse=True):
            if before and key >= before:
                continue
            try:
                report = self.read(key)
            except ValueError:
                continue
            link = report.get("pair") or report.get("proposal") or {}
            if not copy_id or link.get("id") == copy_id:
                yield report

    def history(self, count=30, before=None, copy_id=None):
        result = []
        for report in self.iter_reports(before, copy_id):
            result.append(_brief(report))
            if len(result) == count:
                break
        return result

    def copy_runs(self, obj):
        for record in self.iter_reports(copy_id=obj["id"]):
            yield _brief(record), record

    def usable_inputs(self, report):
        try:
            if self.expects_inputs(report):
                self.read_inputs(report)
            return True
        except (ValueError, OSError):
            return False

    @staticmethod
    def verified_case(case, model, pair=False):
        """Verify both original receipts before using a historic comparison as evidence."""
        if case.get("comparable") is not True or not model:
            return False
        for side in SIDES:
            run = case[side]
            if (run["state"] != "done" or run.get("model") != model or run.get("rerouted")
                    or run.get("provider", "openai") != "openai"
                    or not isinstance(run.get("answer"), str) or not run["answer"].strip()
                    or not isinstance(run.get("thread"), str) or not run["thread"].strip()
                    or run.get("loaded") is not (pair or side == "withSkill")
                    or not all(run.get(k) is True for k in ("isolated", "verified", "submitted"))):
                return False
        return case["baseline"]["thread"] != case["withSkill"]["thread"]

    def previous(self, report, index=None):
        """Same skill snapshot, method and prompt. Do not silently compare different versions."""
        if (report.get("protocol") != PROTOCOL or report.get("provider") != "openai"
                or not report.get("digest") or not isinstance(report.get("files"), list)):
            return {}
        if index is not None and (type(index) is not int or not 0 <= index < len(report["cases"])):
            raise ValueError("题目无效。")
        prompts = {c.get("prompt") for i, c in enumerate(report["cases"]) if index is None or index == i}
        current_verified = False
        for old in islice(self.iter_reports(before=report["id"]), 30):
            if old["skill"]["id"] != report["skill"]["id"] or old["mode"] != report["mode"]:
                continue
            if (old.get("protocol") == PROTOCOL and old.get("provider") == "openai"
                    and old.get("digest") == report["digest"] and old.get("files") == report["files"]
                    and all(old["skill"].get(k) == report["skill"].get(k) for k in ("hash", "path", "version"))
                    and ("fingerprints" not in old or "fingerprints" not in report
                         or old["fingerprints"] == report["fingerprints"])
                    and any(c.get("prompt") in prompts and self.verified_case(c, old["model"]) for c in old["cases"])):
                if not current_verified:
                    if not self.usable_inputs(report):
                        return {}
                    current_verified = True
                if self.usable_inputs(old):
                    return old
        return {}


class Evaluations:
    def __init__(self, catalog):
        self.catalog = catalog
        self.reports = Reports(catalog.data)
        self.copies = Copies(catalog, self.reports)
        self.lock = threading.RLock()
        self.connecting = threading.Lock()
        self.ready = self.draft = self.current = self.worker = None
        self.unsaved = False
        self.stop = threading.Event()

    def ensure_live(self):
        if self.catalog.demo:
            raise ValueError("演示库不接入真实模型。请回到本机库，选择内置样题。")
        if self.catalog.read_only:
            raise ValueError("只读模式下已停用评测执行和记录修改。")

    def connect(self):
        self.ensure_live()
        if not self.connecting.acquire(blocking=False):
            raise ValueError("正在核对连接，请稍后再试。")
        try:
            with self.lock:
                if self.active():
                    raise ValueError("请先结束当前评测。")
                self.ready = self.draft = None
            with Codex(self.catalog.home) as codex:
                connection = codex.probe()
            with self.lock:
                self.ready = (time.monotonic() + 600, connection)
            return {k: v for k, v in connection.items() if k != "account"}
        except Failure:
            raise
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
            raise ValueError("无法确认 Codex 登录、模型或隔离能力，请检查本机客户端。") from None
        finally:
            self.connecting.release()

    def active(self):
        return bool(self.current and self.current["state"] in ACTIVE)

    def resume_plan(self, data):
        if set(data) != {"id"}:
            raise ValueError("续跑只能使用原记录的题目和设置。")
        with self.reports.exclusive():
            record, revision = self.reports.resume_snapshot(data["id"])
        jobs = _remaining(record)
        if not jobs:
            raise ValueError("没有可续跑的未发送任务。已尝试的任务不会重发。")
        changed = "材料、题目或运行环境已变化，无法续跑。请另开一组评测。"
        if (record.get("provider") != "openai" or record.get("protocol") not in (PROTOCOL, PAIR)
                or (record["protocol"] == PAIR) != ("pair" in record)):
            raise ValueError(changed)
        if record.get("protocol") == PAIR:
            link = record["pair"]
            plan = self.copies.plan({**link, "model": record["model"],
                                     "indexes": [v["index"] for v in link["variants"]]}, self.ready[1])
        else:
            settings = {k: record[k] for k in ("mode", "model", "files", "cases")}
            plan = preview(self.catalog, {**settings, "skillId": record["skill"]["id"]}, self.ready[1])
        if (record.get("pair") != plan.get("pair") or len(record["cases"]) != len(plan["cases"]) or
                any(record.get(k) != plan[k] for k in ("version", "effort", "digest", "tasks", "files", "mode")) or
                record.get("fingerprints", plan["fingerprints"]) != plan["fingerprints"] or
                any(record["skill"].get(k) != plan["skill"][k]
                    for k in ("hash", "name", "description", "path", "version")) or
                any(c["prompt"] != old["prompt"] for c, old in zip(plan["cases"], record["cases"]))):
            raise ValueError(changed)
        if self.reports.expects_inputs(record) and self.reports.read_inputs(record) != _packet(plan):
            raise ValueError(changed)
        plan.update(resumeId=record["id"], jobs=jobs, tasks=len(jobs))
        return plan, revision

    def prepare(self, data, resume=False, kind="standard"):
        if self.catalog.demo and not resume:
            connection = {"models": [{"name": "demo", "effort": "low"}], "version": "demo"}
            if kind != "standard":
                plan = self.copies.plan({**data, "model": "demo"}, connection, kind == "proposal")
            else:
                plan = preview(self.catalog, {**data, "model": "demo"}, connection)
            return {**plan, **_packet(plan)}
        self.ensure_live()
        self.draft = None
        if not self.ready or self.ready[0] < time.monotonic():
            raise ValueError("请先检查 Codex 连接，连接信息有效期为 10 分钟。")
        if self.active():
            raise ValueError("每次只运行一组评测。")
        if self.unsaved:
            raise ValueError("当前报告保存失败。请先复制原答，暂时不能开始其他任务。")
        if resume:
            plan, revision = self.resume_plan(data)
        elif kind != "standard":
            plan, revision = self.copies.plan(data, self.ready[1], kind == "proposal"), None
        else:
            plan, revision = preview(self.catalog, data, self.ready[1]), None
        token = secrets.token_urlsafe(26)
        self.draft = (token, {**plan, "account": self.ready[1]["account"], "revision": revision})
        return deepcopy({**plan, **_packet(plan), "token": token})

    def record_for(self, plan):
        if "resumeId" in plan:
            record, revision = self.reports.resume_snapshot(plan["resumeId"])
            if revision != plan["revision"] or _remaining(record) != plan["jobs"]:
                raise ValueError("原记录已更新，请重新打开报告核对未发送的任务。")
            if self.reports.expects_inputs(record):
                self.reports.read_inputs(record)
            event = {k: record.get(k) for k in ("state", "error", "finished")}
            record.setdefault("resumptions", []).append({**event, "started": now(), "jobs": plan["jobs"]})
            record["resumedAt"] = time.time_ns()
            for i, side in plan["jobs"]:
                record["cases"][i][side]["state"] = "queued"
            record.pop("finished", None)
            record.pop("error", None)
            return record
        record = {k: deepcopy(plan[k]) for k in ("model", "effort", "mode", "skill", "files", "fingerprints", "digest",
                                                 "tasks", "version", "masked")}
        cases = [{**c, "baseline": {"state": "queued"}, "withSkill": {"state": "queued"},
                  "comparable": False, "review": "", "note": ""} for c in plan["cases"]]
        key = str(time.time_ns()) + "-" + secrets.token_hex(6)
        record.update(id=key, schema=1, started=now(), cases=cases, provider="openai", protocol=PROTOCOL)
        if "pair" in plan:
            record.update(protocol=PAIR, pair=deepcopy(plan["pair"]))
        if "proposal" in plan:
            cases[0]["baseline"] = {"state": "omitted"}
            record.update(protocol=PROPOSAL, proposal=deepcopy(plan["proposal"]))
        return record

    def start(self, data):
        self.ensure_live()
        if self.active():
            raise ValueError("每次只运行一组评测。")
        if (data.get("confirm") is not True or set(data) != {"token", "confirm"} or not self.draft or
                not self.ready or self.ready[0] < time.monotonic() or not isinstance(data["token"], str)
                or not data["token"].isascii() or not secrets.compare_digest(self.draft[0], data["token"])):
            raise ValueError(EXPIRED)
        _, plan = self.draft
        self.draft = None
        lock = self.reports.exclusive()
        lock.__enter__()
        previous = self.current
        try:
            if "pair" in plan or "proposal" in plan:
                self.copies.check_plan(plan)
            else:
                fresh = source(self.catalog, plan["skill"]["id"], plan["files"], fragments=True)
                if (any(fresh["skill"][k] != plan["skill"][k] for k in ("hash", "path"))
                        or digest(fresh["material"]) != plan["digest"]
                        or any(fresh["referenceInfo"][f]["digest"] != plan["fingerprints"][f] for f in plan["files"])):
                    raise ValueError("技能或参考资料已变化，请重新核对预览。")
            record = self.record_for(plan)
            record.update(state="running", step="复核登录、模型与额度")
            self.reports.begin(record, plan)
            self.unsaved = False
            self.stop = threading.Event()
            self.current = deepcopy(record)
            self.worker = threading.Thread(target=self.run, args=(plan, record, lock),
                                           name="SkillShelf-Codex", daemon=True)
            self.worker.start()
        except BaseException:
            self.current = previous
            lock.__exit__(None, None, None)
            raise
        return _brief(record)

    def publish(self, report):
        self.reports.save(report)
        with self.lock:
            self.current = deepcopy(report)
            if self.stop.is_set() and self.active():
                self.current["state"] = "stopping"

    def progress(self, step, size):
        # Keep live progress in memory. Do not write an incomplete answer for each chunk.
        with self.lock:
            if self.active():
                self.current["step"] = f"{step} · 已收到 {size:,} 字"

    def run(self, plan, report, lock):
        outcome, error = "completed", ""
        deadline = time.monotonic() + 900
        try:
            with Codex(self.catalog.home, self.stop) as codex:
                codex.batch_deadline = deadline
                updated = codex.probe()
                if (updated["account"] != plan["account"] or plan["version"] != updated["version"] or
                        not any(x["name"] == plan["model"] and x["effort"] == plan["effort"]
                                for x in updated["models"])):
                    raise Failure("登录账号、客户端版本或可用模型已改变，请重新检查连接。")
                codex.on_submitted = lambda: self.publish(report)
                codex.on_progress = lambda size: self.progress(report["step"], size)
                if "resumeId" in plan and hasattr(codex, "threads"):
                    codex.threads.update(c[k]["thread"] for c in report["cases"] for k in SIDES if c[k].get("thread"))
                jobs = plan.get("jobs") or _jobs(report["cases"])
                for position, (index, side) in enumerate(jobs):
                    if self.stop.is_set():
                        raise Stopped()
                    if time.monotonic() >= deadline:
                        raise Failure("本次评测已达到时间上限，未继续发送。")
                    case = report["cases"][index]
                    row = case[side]
                    if row != {"state": "queued"}:
                        raise Failure("任务已有执行痕迹，已停止以免重发。")
                    turn_plan, supplied = _turn(plan, index, side)
                    label = "提供技能" if supplied else "不提供技能"
                    if "pair" in plan:
                        label = "副本" if side == "withSkill" else "原版"
                    report["step"] = "正在生成修订稿" if "proposal" in plan else f"第 {index+1} 题 · {label}"
                    row["state"] = "running"
                    self.publish(report)
                    start = time.monotonic()
                    try:
                        codex.run_turn(turn_plan, case, supplied, row)
                    finally:
                        row["elapsed"] = round(time.monotonic() - start, 2)
                    terms = dict.fromkeys(t.strip() for t in re.split(r"[,，\n]", case["terms"]) if t.strip())
                    row["checks"] = {term: term.casefold() in row["answer"].casefold() for term in terms}
                    row["state"] = "done"
                    _compare(case, pair="pair" in plan)
                    self.publish(report)
                    if row.get("exhausted") and position + 1 < len(jobs):
                        raise Failure(LIMITS)
                if _brief(report)["done"] < report["tasks"]:
                    outcome, error = "partial", "续跑已结束。之前未完成的任务保留原记录，未重新发送。"
        except Stopped:
            outcome, error = "stopped", "评测已停止。已发出的请求仍可能消耗额度。"
        except Failure as exc:
            outcome, error = "failed", str(exc)
        except Exception:
            outcome, error = "failed", "客户端连接、协议或本机记录写入异常。已停止后续任务，没有自动重试。"
        finally:
            _finish(report, outcome, error)
            with self.lock:
                try:
                    self.publish(report)
                except (ValueError, OSError):
                    _finish(report, "failed", "本机保存失败。请在退出前复制本页原答。")
                    self.unsaved = True
                    self.current = deepcopy(report)
                finally:
                    lock.__exit__(None, None, None)

    def get(self, key):
        if (self.active() or self.unsaved) and self.current["id"] == key:
            return deepcopy(self.current)
        return self.reports.read(key)

    def first_inputs(self, key):
        report = self.get(key)
        saved = True
        try:
            saved = self.reports.expects_inputs(report)
            if saved:
                packet = self.reports.read_inputs(report)
            else:
                if report.get("protocol") == PROTOCOL:
                    snap = source(self.catalog, report["skill"]["id"], report["files"], fragments=True)
                    if (digest(snap["material"]) != report["digest"] or
                            any(snap["skill"][k] != report["skill"][k] for k in ("hash", "path", "description", "name"))):
                        raise ValueError()
                    materials = {"material": snap["material"]}
                else:
                    materials = self.copies.historical_materials(report)
                packet = _packet({**report, **materials, "common": [BASE, GUIDANCE]})
            for row in packet["inputs"]:
                out = report["cases"][row["index"]][row["side"]]
                row.update(state=out["state"], loaded=out.get("loaded") is True, verified=out.get("verified") is True,
                           submitted=out.get("submitted") is True or out["state"] == "done")
        except (ValueError, OSError, KeyError, TypeError, IndexError, RuntimeError):
            note = ("首次输入快照缺失或已变化。" if saved else "旧记录未保存完整输入，无法核对当时的材料。")
            return {"source": "unavailable", "inputs": [], "common": [], "note": note + "原题和已保存的原答仍可查看。"}
        return {**packet, "source": "saved" if saved else "reconstructed",
                "note": ("首次确认的输入快照。是否发送及读取，请分别核对各任务回执。" if saved else
                         "旧记录按当时的题目和材料摘要复原。共同指令、工具说明与封装按现有协议展示，未留存首次请求全文。")}

    def review(self, data):
        self.ensure_live()
        with self.reports.exclusive():
            report = _normalize(self.reports.read(data.get("id"), False))
            index = data.get("index")
            if type(index) is not int or not 0 <= index < len(report["cases"]):
                raise ValueError("题目无效。")
            case = report["cases"][index]
            # Older clients omit expected. Compare only the edited case, under the same write lock.
            if "expected" in data:
                expected = data["expected"]
                if (not isinstance(expected, dict) or set(expected) != {"review", "note"}
                        or expected["review"] not in VALID_REVIEWS or not isinstance(expected["note"], str)):
                    raise ValueError("原复核信息无效，请重新加载本题。")
                if expected != {field: case.get(field, "") for field in ("review", "note")}:
                    raise ValueError("这道题已在其他窗口更新，请重新加载本题后再保存。")
            verdict = data.get("review", "")
            if verdict not in VALID_REVIEWS or verdict not in ("", "invalid") and not case["comparable"]:
                raise ValueError("此题缺少可比证据，不能判定优劣。")
            case.update(review=verdict, note=text(data.get("note", ""), 1000, "复核备注"))
            self.reports.save(report)
            if self.current and self.current["id"] == report["id"]:
                self.current = deepcopy(report)
            return report

    def request(self, action, data):
        if action == "eval-connect":
            return self.connect()
        if action == "eval-options":
            result = source(self.catalog, data.get("id"), options=True)
            return {k: v for k, v in result.items() if k != "material"}
        with self.lock:
            if action in ("eval-pair-preview", "eval-proposal-preview"):
                return self.prepare(data, kind="pair" if action == "eval-pair-preview" else "proposal")
            if action.startswith("eval-copy-"):
                return self.copies.request(action[len("eval-copy-"):], data)
            if action in ("eval-preview", "eval-resume-preview"):
                return self.prepare(data, resume=action == "eval-resume-preview")
            if action == "eval-cancel":
                token = data.get("token")
                if (self.draft and isinstance(token, str) and token.isascii()
                        and secrets.compare_digest(self.draft[0], token)):
                    self.draft = None
                    return {"cancelled": True}
                return {"cancelled": False}
            if action == "eval-start":
                return self.start(data)
            if action == "eval-status":
                latest = _brief(self.current) if self.active() or self.unsaved else self.reports.latest()
                return {"latest": latest, "canStop": self.active()}
            if action == "eval-history":
                rows = self.reports.history(31, data.get("before"))
                return {"records": rows[:30], "more": len(rows) > 30}
            if action == "eval-report":
                return self.get(data.get("id"))
            if action == "eval-inputs":
                return self.first_inputs(data.get("id"))
            if action == "eval-previous":
                return self.reports.previous(self.get(data.get("id")), data.get("index"))
            if action == "eval-stop":
                self.ensure_live()
                if not self.active() or self.current["id"] != data.get("id"):
                    raise ValueError("当前评测已结束或来自其他窗口。")
                self.stop.set()
                self.current["state"] = "stopping"
                return _brief(self.current)
            if action == "eval-review":
                return self.review(data)
            if action == "eval-remove":
                self.ensure_live()
                key = data.get("id")
                if data.get("confirm") is not True or self.active():
                    raise ValueError("请在评测结束后确认删除。")
                with self.reports.exclusive():
                    self.reports.inputs_path(key).unlink(missing_ok=True)
                    self.reports.path_for(key).unlink()
                    if self.current and self.current["id"] == key:
                        self.current = None
                        self.unsaved = False
                return {"deleted": True}
        raise ValueError("评测请求无效。")

    def close(self):
        with self.lock:
            self.stop.set()
            worker = self.worker
        if worker and worker.is_alive():
            worker.join(5)
