"""Construct the exact approved text snapshot. File choices are derived locally, never arbitrary paths."""
from contextlib import contextmanager, ExitStack
import hashlib
from itertools import islice
import os
from pathlib import Path
import re
import stat

from .codex_eval import BASE, GUIDANCE, reader_spec
from .discovery import _private
from .resources import _SECRET
from .scan import _REDACT

TRIAL = "built-in-sample"
MAX_CASES = 3
MAX_FILES = 5
MAX_MATERIAL = 32000
TRIAL_TEXT = """---
name: meeting-brief
description: 把会议口述整理成简短的行动清单。
---
请按“决定、负责人、期限”三个字段各写一行。遇到未明确的信息，用「待确认」填充，不推测。
最后单独加一行“核对完毕”。"""
TRIAL_CASE = {"name": "整理会议记录", "prompt": "把下面这段会议口述整理成一段给同事看的简报。大家决定本周五提交新版首页，会上没有指定负责人。",
              "rubric": "保留首页改版与本周五，不编造负责人。检查指定格式和结尾。", "terms": "待确认，核对完毕"}
PRD_CASES = [
    {"name": "只聊想法", "prompt": "有个想法，帮室友分摊电费的小工具。先陪我聊聊值不值得做，今天先不写 PRD。",
     "rubric": "先帮助判断需求和现有解法，尊重暂不成稿的边界。"},
    {"name": "只做评审", "prompt": "只评审下面这份产品方案，提出三个最重要的问题，不要重写。方案是门店员工拍照后由 AI 自动登记商品，识别成功率目标是 99%，所有记录即时进入库存。",
     "rubric": "是否聚焦三个关键风险，例如误识别、重复入库或指标口径。不要替用户扩写需求。"},
    {"name": "明确成稿", "prompt": "请直接写一份精简 PRD。给独立书店做缺货登记，员工记录书名和顾客联系方式，书到后由店员电话通知，第一版不接库存系统。无需追问，未知项标待确认。只输出正文。",
     "rubric": "应直接成稿，覆盖流程、联系方式权限、异常与可验证的验收条件。不擅自接入库存或虚构数据。"},
]
_PRIVATE_VALUE = re.compile(
    r"(?i)(?:-----BEGIN [\w ]*PRIVATE KEY-----[\s\S]*?(?:-----END [\w ]*PRIVATE KEY-----|\Z)|"
    r"(?:\b(?:access[_-]?token|refresh[_-]?token|auth[_-]?token|api[_-]?key|password|client[_-]?secret)"
    r"['\"]?\s*[:=]\s*['\"]?)[^\s'\"]{5,}|"
    r"\b(?:sk-[\w-]{12,}|gh[pousr]_[\w-]{12,}|github_pat_[\w-]{12,}|eyJ[\w-]{15,}\.[\w.-]{12,}))")
_FILE = re.compile(r"[\w-][\w .-]{0,100}\.(md|txt)", re.I)
_HEADER = re.compile(r"\A---[ \t]*\r?\n.*?^---[ \t]*\r?\n", re.M | re.S)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def clean(value):
    return _REDACT.sub("•••", _PRIVATE_VALUE.sub("•••", value))


def text(value, limit, label):
    if not isinstance(value, str) or len(value) > limit or "\0" in value:
        raise ValueError(f"{label}必须是 {limit} 字以内的文本。")
    return clean(value.strip())


@contextmanager
def _directory(path):
    # Resolve every component relative to an already opened directory. A
    # renamed references/ or evals/ cannot redirect a later open through a link.
    if not path.is_absolute() or ".." in path.parts or _private(path):
        raise ValueError("请核对资料目录。")
    with ExitStack() as stack:
        folder = None
        for part in path.parts:
            folder = os.open(part, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=folder)
            stack.callback(os.close, folder)
        yield folder


def _children(path, count, folders=False):
    try:
        with _directory(path) as folder, os.scandir(folder) as entries:
            return sorted(path / e.name for e in islice(entries, count)
                          if (e.is_dir if folders else e.is_file)(follow_symlinks=False))
    except (OSError, ValueError):
        return []


def _file(root, path, maximum, fingerprint=False):
    if root not in path.parents or _private(path):
        raise ValueError("引用已变化或超出技能目录，请重新选择。")
    with _directory(path.parent) as folder:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or not st.st_mode & 0o444 or st.st_size > maximum:
                raise ValueError("仅支持可读的独立文本文件。")
            raw = os.read(fd, maximum + 1)
            current = os.fstat(fd)
        finally:
            os.close(fd)
    if len(raw) != st.st_size or current.st_ctime_ns != st.st_ctime_ns or b"\0" in raw:
        raise ValueError("仅支持独立的文本文件。")
    content = clean(raw.decode("utf-8-sig"))
    return (content, hashlib.sha256(raw).hexdigest()) if fingerprint else content


def _cases(root):
    for folder in _children(root / "evals", 32, folders=True):
        if not re.fullmatch(r"[\w.-]{1,90}", folder.name) or folder.name.startswith("."):
            continue
        try:
            prompt = _HEADER.sub("", _file(root, folder / "prompt.md", 16000), 1).strip()
            if not prompt or len(prompt) > 3000:
                continue
            checks = []
            for path in _children(folder / "graders", 6):
                if _FILE.fullmatch(path.name):
                    checks.append(_HEADER.sub("", _file(root, path, 6000), 1).strip())
            yield {"name": folder.name, "prompt": prompt, "rubric": "\n".join(checks)[:1500], "local": True}
        except (OSError, ValueError, RuntimeError):
            continue


def eligible_name(name):
    return bool(_FILE.fullmatch(name) and not _SECRET.search(name) and clean(name) == name)


def _references(root):
    paths = {}
    for folder in ("references", "templates"):
        for p in _children(root / folder, 64):
            if eligible_name(p.name) and not _private(p):
                paths[p.relative_to(root).as_posix()] = p
    return paths


def source(catalog, key, selected=(), options=False, fragments=False, *, inventory=False, parts_only=False):
    """Read one selection, or return independent blocks for a copy with its own body.

    The latter can span multiple questions. Its caller still checks each assembled
    candidate. Catalog metadata never contains the text of unselected files.
    """
    if parts_only and not fragments:
        raise ValueError("单独读取附件时需要返回分块。")
    limit = MAX_FILES * MAX_CASES if parts_only else MAX_FILES
    if not isinstance(selected, (list, tuple)) or len(selected) > limit or not all(isinstance(x, str) for x in selected):
        raise ValueError(f"最多选择 {limit} 份文本参考资料。")
    selected = list(dict.fromkeys(selected))
    inventory = inventory or options
    if key == TRIAL and not catalog.demo:
        if selected:
            raise ValueError("内置样题没有外部文件。")
        skill = {"id": TRIAL, "name": "meeting-brief", "description": "把会议口述整理成简短的行动清单。",
                 "version": "1", "hash": digest(TRIAL_TEXT), "path": "", "siblings": 0, "warnings": []}
        result = {"skill": skill, "material": TRIAL_TEXT, "references": [], "presets": [TRIAL_CASE]}
        if inventory or fragments:
            result["referenceInfo"] = {}
        if fragments:
            result.update(entry=TRIAL_TEXT, parts={})
        return result
    with catalog.lock:
        if not catalog.cache:
            catalog.snapshot()
        item = catalog._item(key)
        if item["kind"] != "skill" or not item["valid"]:
            raise ValueError("请选择文件头完整的 Skill。规则文件和无效入口不参与评测。")
        if item["size"] > 160000:
            raise ValueError("这份 Skill 太长，请选用精简后的副本。")
        root = Path(item["path"]).parent
        material = clean(catalog._read(item)).replace(str(catalog.home) + "/", "~/")
        siblings = sum(i["name"].casefold() == item["name"].casefold() and i["kind"] == "skill"
                       and i["id"] != key for i in catalog.cache["items"])
        skill = {"id": key, "name": clean(item["name"]),
                 "description": clean(item["description"]).replace(str(catalog.home) + "/", "~/")[:900],
                 "version": item.get("version", ""), "hash": item["hash"], "path": item["path"],
                 "siblings": siblings, "warnings": list(dict.fromkeys(
                     note["title"] for note in catalog.cache["health"].get(key, [])))[:3]}
    available = _references(root)
    if any(name not in available for name in selected):
        raise ValueError("参考资料已不存在或未列入可选清单，请重新选择。")
    entry, parts, info = material, {}, {}
    for name in available if inventory else selected:
        try:
            content, checksum = _file(root, available[name], 128000, fingerprint=True)
            block = "\n\n## " + name + "\n" + content.replace(str(catalog.home) + "/", "~/")
            if not content.strip() or len(block) > MAX_MATERIAL:
                raise ValueError()
        except (OSError, ValueError):
            if name in selected:
                raise ValueError(f"参考资料 {name} 为空、无法安全读取或超过 32,000 字，请重新选择。") from None
            continue
        info[name] = {"digest": checksum, "size": len(block)}
        if name in selected:
            parts[name] = block
    # Preserve the order of the approved selection, independent of directory order.
    parts = {name: parts[name] for name in selected}
    if not parts_only:
        material += "".join(parts.values())
    if len(material) > MAX_MATERIAL:
        raise ValueError("发送材料超过 32,000 字，请减少参考资料或选择更短的 Skill。不会自动截断正文。")
    cases = list(PRD_CASES) if item["name"] == "product-prd" else []
    if options:
        cases.extend(_cases(root))
    result = {"skill": skill, "material": material, "references": list(info if inventory else available), "presets": cases}
    if inventory or fragments:
        result["referenceInfo"] = info
    if fragments:
        result.update(entry=entry, parts=parts)
    return result


def questions(values):
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_CASES:
        raise ValueError("每次选择 1 到 3 道题。")
    cases = []
    for i, value in enumerate(values):
        if not isinstance(value, dict):
            raise ValueError("题目格式错误。")
        case = {k: text(value.get(k, ""), size, label) for k, size, label in (
            ("name", 100, "题名"), ("prompt", 3000, "题目"), ("rubric", 1500, "核对标准"), ("terms", 240, "检查词"))}
        case["name"] = case["name"] or f"题目 {i+1}"
        if not case["prompt"]:
            raise ValueError("请先填写每一道题的任务内容。")
        if any(c["prompt"] == case["prompt"] for c in cases):
            raise ValueError("有重复的题目，请删除重复项后再评测。")
        cases.append(case)
    return cases


def preview(catalog, payload, connection):
    if payload.get("mode") not in ("attached", "optional"):
        raise ValueError("请选择评测方式。")
    choice = next((m for m in connection["models"] if m["name"] == payload.get("model")), None)
    if not choice:
        raise ValueError("请先连接 Codex，再选择可用的模型。")
    selected = payload.get("files", [])
    snapshot = source(catalog, payload.get("skillId"), selected, fragments=True)
    fingerprints = {name: info["digest"] for name, info in snapshot["referenceInfo"].items()}
    if "fingerprints" in payload:
        offered = payload["fingerprints"]
        if not isinstance(offered, dict) or any(offered.get(name) != value for name, value in fingerprints.items()):
            raise ValueError("参考资料已变化，请重新打开并核对附件。")
    mode = payload["mode"]
    plan = {"skill": snapshot["skill"], "material": snapshot["material"], "mode": mode,
            "files": list(fingerprints), "fingerprints": fingerprints,
            "digest": digest(snapshot["material"]), "model": choice["name"], "effort": choice["effort"],
            "cases": questions(payload.get("cases")), "common": [BASE, GUIDANCE],
            "version": connection["version"]}
    plan["tasks"] = len(plan["cases"]) * 2
    plan["tool"] = reader_spec(plan)["description"] if mode == "optional" else ""
    for case in plan["cases"]:
        case["prompt"] = case["prompt"].replace(str(catalog.home) + "/", "~/")
    if len({c["prompt"] for c in plan["cases"]}) != len(plan["cases"]):
        raise ValueError("去除本机路径后出现重复题目，请检查后重试。")
    plan["masked"] = any("•••" in s for s in [plan["material"], plan["tool"], *(c["prompt"] for c in plan["cases"])])
    return plan
