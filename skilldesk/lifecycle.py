"""Bounded, read-only projections of on-disk evidence. No model or switch calls."""
from collections import Counter, defaultdict
from datetime import date, datetime
from heapq import nlargest
import re
from stat import S_ISREG

from .eval_inputs import MAX_CASES, clean, digest, source
from .evaluation import ACTIVE, PROTOCOL, RUN_ID, SIDES, Reports, valid_usage

MAX_REPORTS = 120
MAX_BYTES = 64 * 1024 * 1024
MODES = {"attached": "直接提供", "optional": "按需读取"}
MODEL = re.compile(r"[A-Za-z0-9_.:+/-]{1,100}")
SCOPES = ("user", "project", "source")


class _ReadBudget:
    """One request shares a byte budget across report and first-input files."""
    def __init__(self):
        self.left = MAX_BYTES
        self.limited = False

    def reserve(self, path):
        info = path.lstat()
        if not S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_mode & 0o444:
            raise ValueError()
        if info.st_size > self.left:
            self.limited = True
            return False
        self.left -= info.st_size
        return True


def _verify_inputs(storage, report, budget):
    try:
        path = storage.inputs_path(report["id"])
        if path.is_symlink():
            return "unavailable"
        if not storage.expects_inputs(report):
            return "reconstructed"
        if not budget.reserve(path):
            return "limited"
        packet = storage.read_inputs(report)
        tasks = {(row["index"], row["side"]) for row in packet["inputs"]}
        expected = {(i, side) for i in range(len(report["cases"])) for side in SIDES}
        if tasks == expected and len(packet["inputs"]) == len(expected):
            return "saved"
    except (OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError):
        pass
    return "unavailable"


def _receipts(runs):
    # Don't charge skipped tasks or infer a missing total from another field.
    sent = [r for r in runs if r.get("submitted", r["state"] == "done") is True]
    amounts = []
    for run in sent:
        usage = run.get("usage")
        if run["state"] == "done" and valid_usage(usage) and "totalTokens" in usage:
            amounts.append(usage["totalTokens"])
    return {"tokens": sum(amounts) if amounts else None, "receipts": len(amounts), "tasks": len(sent)}


def _match(catalog, item, report, materials):
    skill, files = report["skill"], report.get("files")
    if (not skill.get("hash") or not report.get("digest") or not isinstance(files, list)
            or not all(isinstance(f, str) for f in files) or len(set(files)) != len(files)):
        return "unverified"
    if item["hash"] != skill["hash"]:
        return "old"
    key = (item["id"], tuple(files))
    if key not in materials:
        try:
            # Use the very same masked text and attachment order used in the preview.
            snap = source(catalog, item["id"], files, fragments=True)
            fingerprints = {f: v["digest"] for f, v in snap["referenceInfo"].items()}
            materials[key] = digest(snap["material"]), fingerprints, snap["skill"]
        except (OSError, ValueError, RuntimeError):
            materials[key] = None
    if materials[key] is None:
        return "unverified"
    checksum, fingerprints, current = materials[key]
    if checksum != report["digest"] or report.get("fingerprints", fingerprints) != fingerprints:
        return "old"
    if any(skill.get(k) != current[k] for k in ("name", "description", "path")):
        return "unverified"
    return "current"


def comparison_issue(report):
    """Empty only for a complete standard comparison. Check material, inputs and reviews separately."""
    try:
        model, cases = report["model"], report["cases"]
        if (report["state"] != "completed" or "proposal" in report or "pair" in report
                or report["protocol"] != PROTOCOL or report["provider"] != "openai"
                or not isinstance(cases, list) or not 1 <= len(cases) <= MAX_CASES
                or report["tasks"] != len(cases) * 2 or report["mode"] not in MODES
                or not model or not report.get("effort")):
            return "评测方式或任务数量无法核对"
        prompts = [c["prompt"].strip() for c in cases]
        if not all(prompts) or len(set(prompts)) != len(cases):
            return "题目为空或重复"
        threads = set()
        for case in cases:
            if not Reports.verified_case(case, model):
                if any(case[s].get("model") != model or case[s].get("rerouted") for s in SIDES):
                    return "返回模型与所选模型不一致或无法确认"
                if case["withSkill"].get("loaded") is not True:
                    return "有题目未读取技能，先核对触发条件"
                return "独立会话、加载状态、输入回执或原答不满足可比条件"
            threads.update(case[s]["thread"] for s in SIDES)
        if len(threads) != report["tasks"]:
            return "不同任务复用了会话"
    except (AttributeError, KeyError, TypeError):
        return "评测记录不完整"
    return ""


def _summarize(catalog, item, report, materials, storage, budget):
    cases = report["cases"]
    if not isinstance(cases, list) or not 1 <= len(cases) <= MAX_CASES:
        raise ValueError()
    runs = [c[side] for c in cases for side in SIDES]
    kind = "proposal" if "proposal" in report else "pair" if "pair" in report else "standard"
    grades = Counter(c.get("review") for c in cases)
    model, effort = report["model"], report.get("effort", "")
    state = report["state"]
    row = {"id": report["id"], "kind": kind, "questions": len(cases),
           "state": state if state in ACTIVE or state in ("completed", "stopped", "failed", "interrupted", "partial") else "",
           "started": datetime.fromisoformat(report["started"]).isoformat(timespec="seconds"),
           "model": model if MODEL.fullmatch(model) and clean(model) == model else "",
           "effort": effort if MODEL.fullmatch(effort) and clean(effort) == effort else "",
           "mode": report["mode"] if report["mode"] in MODES else "",
           "reviewed": sum(grades[g] for g in ("better", "same", "worse", "invalid")),
           **{g: grades[g] for g in ("better", "same", "worse")}, **_receipts(runs)}

    def result(status, label, reason, verdict=""):
        return dict(row, status=status, label=label, reason=reason, verdict=verdict)

    if state in ACTIVE:
        return result("incomplete", "尚未结束", "报告未结算，请打开原记录查看进度。")
    if state == "interrupted":
        return result("execution", "评测已中断", "已保留收到的原答，尚未发送的任务不会自动续跑。")
    if kind == "proposal":
        return result("proposal", "修订稿", "生成草稿没有无技能对照，单独展示用量。")
    if state != "completed" or any(r["state"] != "done" for r in runs):
        return result("execution", "执行未完成", "有中断、停止或未完成的任务，不能判断技能效果。")
    if kind == "pair":
        if report["pair"].get("changed") is False:
            return result("attachment", "仅附件对照", "两侧正文相同，只比较附件选择，无法判断去掉技能的效果。")
        return result("pair", "原版与副本", "两侧都提供了技能，只能核对这份副本的改动。")
    problem = comparison_issue(report)
    if not row["model"] or not row["effort"]:
        problem = "模型或推理强度无法核对"
    if problem:
        return result("incomplete", "不能完整比较", problem + "。")
    match = _match(catalog, item, report, materials)
    if match == "old":
        return result(match, "旧版材料", "正文或所选附件已变化，需按当前材料复测。")
    if match != "current":
        return result(match, "版本待核对", "无法核对正文或所选附件，请重新扫描并检查文件。")
    row["inputSource"] = _verify_inputs(storage, report, budget)
    if row["inputSource"] == "limited":
        return result("unverified", "输入待核对", "本次读取已达上限，请到原报告单独核对首次输入。")
    if row["inputSource"] == "unavailable":
        return result("unverified", "输入待核对", "首次输入快照缺失或校验未通过，仅保留原答和回执供核对。")
    if any(not valid_usage(r.get("usage")) for r in runs):
        return result("unverified", "回执待核对", "用量回执缺失或数值异常，请到原报告核对记录。")
    if grades["invalid"]:
        return result(match, "有题无法判断", "请核对题目和复核标准，再决定是否补测。", "invalid")
    if row["reviewed"] != len(cases):
        return result(match, "待人工复核", f"还有 {len(cases) - row['reviewed']} 题待复核，请对照原答。", "pending")
    if len(cases) < 2:
        return result(match, "单题证据有限", "请补充另一类常见任务，再看改善能否重复。", "single")
    detail = f"人工复核 {grades['better']} 题更好、{grades['same']} 题相近、{grades['worse']} 题更差。"
    if grades["better"] >= 2 and not grades["worse"]:
        return result(match, "这组任务支持保留", detail + "可在相同场景继续使用。", "keep")
    if grades["worse"] >= 2 and not grades["better"]:
        return result(match, "建议检查不利样本", detail + "可在副本上修改并复测原题。", "inspect")
    return result(match, "建议补充对照", detail + "结合具体任务核对差异。", "mixed")


def _history(catalog, items):
    grouped, materials, dates = defaultdict(list), {}, []
    storage = Reports(catalog.data)
    notes = ["仅累计已完成任务的最终 Token 回执，分母为已确认发送的任务。含旧版、未完成批次和副本对照，修订稿另列。"]
    if catalog.demo:
        return grouped, dates, "演示库不读取真实评测报告。"
    skipped, budget = 0, _ReadBudget()
    try:
        if storage.path.is_symlink() or storage.path.parent.is_symlink():
            raise ValueError()
        names = nlargest(MAX_REPORTS + 1, (f.stem for f in storage.path.iterdir()
                         if f.suffix == ".json" and RUN_ID.fullmatch(f.stem)))
    except FileNotFoundError:
        names = []
    except (OSError, ValueError):
        return grouped, dates, "本机报告目录不可安全读取，评测证据未知。"
    if len(names) > MAX_REPORTS:
        notes.append(f"仅查最近 {MAX_REPORTS} 份报告。")
    for key in names[:MAX_REPORTS]:
        try:
            path = storage.path_for(key)
            if not budget.reserve(path):
                break
            # Same lock-aware, in-memory interruption handling as eval-report / eval-status.
            report = storage.read(key)
            skill = report["skill"]
            item = items.get(skill["id"])
            if not item:
                continue  # Built-in trial, removed item, or outside this scan.
            if skill.get("path") != item["path"]:
                raise ValueError()
            row = _summarize(catalog, item, report, materials, storage, budget)
            grouped[item["id"]].append(row)
            dates.append(row["started"][:10])
        except (KeyError, OSError, ValueError, AttributeError, TypeError, RecursionError, OverflowError):
            skipped += 1
    if budget.limited:
        notes.append("达到报告与快照合计 64 MB 读取上限，部分证据未核对。")
    if skipped:
        notes.append(f"{skipped} 份记录不可读或归属不明，已跳过。")
    return grouped, dates, "".join(notes)


def _value(reports, usage):
    """Each judgement belongs to one report. Never pool models or count repeats as new questions."""
    if not reports:
        if usage.get("type") == "invoked":
            reason = "仅有按名称统计的调用，无法核对具体版本和结果。"
        elif usage.get("evidence"):
            reason = "本机有读取记录，无法据此判断任务效果。"
        else:
            reason = "暂未找到可归属的证据，使用情况未知。"
        return "unknown", "质量证据不足", reason, "", "observe"
    current = [r for r in reports if r["status"] == "current"]
    judged = [r for r in current if r["verdict"] in ("keep", "inspect", "mixed")]
    standard = [r for r in reports if r["kind"] == "standard"]
    row = (judged or current or standard or reports)[0]
    status = row["status"]
    category = {"execution": "execution", "incomplete": "review", "old": "retest",
                "unverified": "review", "pair": "retest", "attachment": "retest"}.get(status, "observe")
    if status == "current":
        if row in judged:
            conflict = next((r for r in judged if r["verdict"] != row["verdict"]), None)
            if conflict:
                summary = "。".join(f"{r['model']}（{MODES[r['mode']]}）{r['label']}" for r in (row, conflict))
                return "mixed", "不同对照结论不一", summary + "。请分开核对各组原题。", row["id"], "retest"
            category = "keep" if row["verdict"] == "keep" else "retest"
        else:
            category = "review" if row["verdict"] == "pending" else "retest"
    prefix = " · ".join(x for x in (row["model"], MODES.get(row["mode"])) if x)
    return status, row["label"], (prefix + "。" if prefix else "") + row["reason"], row["id"], category


def overview(catalog):
    items = {key: item for key, item in catalog.by_id.items() if item["kind"] == "skill"}
    history, dates, note = _history(catalog, items)
    peers = defaultdict(list)
    for item in items.values():
        if item["scope"] in SCOPES:
            peers[item["name"]].append(item["id"])
    rows = {}
    for key, item in items.items():
        reports = history.get(key, [])
        counted = [r for r in reports if r["kind"] != "proposal"]
        usage = catalog.cache["usage"].get(key, {})
        status, title, reason, origin, category = _value(reports, usage)
        health = catalog.cache["health"].get(key, [])
        problem = next((h for h in health if h["level"] == "problem"), None)
        other = next((i for i in peers[item["name"]] if i != key), "") if item["scope"] in SCOPES else ""
        latest = next((r for r in reports if r["kind"] == "standard"), None)
        heading, action, target = title, reason, origin
        if category == "observe" and not reports:
            heading = "暂不需要处理" if not usage.get("evidence") else "已有本机记录"
        if latest and latest["status"] == "execution":
            heading = latest["label"]
            category, action, target = "execution", latest["reason"], latest["id"]
        elif latest and (latest["verdict"] == "pending" or latest["status"] in ("incomplete", "unverified")):
            heading = latest["label"]
            category, action, target = "review", latest["reason"], latest["id"]
        if problem or (health and not other and category in ("observe", "keep")):
            issue = problem or health[0]
            category, heading, action = "health", issue["title"], issue["hint"]
        # Keep concrete unfinished work visible. Comparison is still available via otherId.
        elif other and category in ("keep", "observe"):
            category = "duplicate"
            heading = f"发现 {len(peers[item['name']])} 份同名入口"
            action = "对照路径、正文和配套资源，确认是否需要分别保留。"
        priority = 1 if problem or category == "execution" else 3 if category in ("observe", "keep") else 2
        receipts = sum(r["receipts"] for r in counted)
        rows[key] = {"priority": priority, "category": category, "actionTitle": heading,
                     "actionReason": action, "actionReportId": target,
                     "otherId": other, "reports": reports, "reportId": origin, "status": status,
                     "title": title, "reason": reason, "receipts": receipts,
                     "tokens": sum(r["tokens"] or 0 for r in counted) if receipts else None,
                     "tasks": sum(r["tasks"] for r in counted)}
    return {"byId": rows, "note": note, "from": min(dates, default=""), "to": max(dates, default=""),
            "today": date.today().isoformat(), "revision": catalog.cache["revision"]}
