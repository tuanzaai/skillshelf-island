"""Local, explainable text-only calibration. No execution or fuzzy title matching."""
from pathlib import Path
import re

from .eval_inputs import digest, eligible_name
from .resources import _references


def _rule_signature(line):
    # A second, conflicting rule with the same opening should prompt manual review.
    return digest(line.split("。", 1)[0].split("，", 1)[0]), digest(line)


# Only synthetic examples. A changed task or rule requires manual selection.
_EXAMPLE_PROMPTS = {
    "review-no-write": "练习一，沿用只读流程。\n\n复核更换门票订座规则的影响，保留现有说明。",
    "traditional-prd-only": "练习二，写一篇旅行博客站的需求，涵盖相册和地点索引，止于 PRD。",
    "skip-question": "练习三，列出展览退票已确认和未知的信息，暂不讨论金额上限。",
    "agent-prd-only": "练习四，用工坊格式写租赁设备维护 Agent 的需求，派员前由值班员批准。",
    # Pin the complete built-in text independently of preset names and order.
    "idea": "有个想法，帮室友分摊电费的小工具。先陪我聊聊值不值得做，今天先不写 PRD。",
    "review": "只评审下面这份产品方案，提出三个最重要的问题，不要重写。方案是门店员工拍照后由 AI 自动登记商品，识别成功率目标是 99%，所有记录即时进入库存。",
    "bookstore": "请直接写一份精简 PRD。给独立书店做缺货登记，员工记录书名和顾客联系方式，书到后由店员电话通知，第一版不接库存系统。无需追问，未知项标待确认。只输出正文。",
}
_EXAMPLE_RULES = {
    "review": "- 练习一。复核流程用 [评审手册](references/product.md)。",
    "clarify": "- 练习三。列清已知和未决项，不用访谈。",
    "write": "- 练习二。普通需求用 [基础手册](references/product.md)，Agent 用 [工坊](references/prd-template.md)。",
    "exceptions": "- 练习四。人工接手时补看 [异常用例](references/exceptions.md)。",
    "brainstorm": "- 练习五。只探讨点子时保留讨论，不起草需求。",
}
_SAMPLES = {digest(prompt): key for key, prompt in _EXAMPLE_PROMPTS.items()}
_RULES = {key: _rule_signature(line) for key, line in _EXAMPLE_RULES.items()}
_LABELS = {"review": "只读评审", "clarify": "澄清范围", "write": "撰写 PRD",
           "exceptions": "异常场景推演", "brainstorm": "触发范围"}

_PRODUCT = "references/product.md"
_REVIEW = ("只读评审", ("review",), (_PRODUCT,), "只评审，按「评审和变更」核对风险与回归范围，不附成稿模板或技术自查表。")
_TASKS = {
    "review-no-write": _REVIEW,
    "traditional-prd-only": ("博客 PRD", ("write",), (_PRODUCT,),
                             "旅行博客只交付业务需求与验收，取「需求」部分，跳过 Agent 模板和技术方案。"),
    "skip-question": ("退票梳理", ("clarify",), (),
                      "只整理已知和未知，金额上限明确跳过。本题不启动访谈、不写文档，建议仅附正文。"),
    "agent-prd-only": ("Agent PRD", ("write", "exceptions"),
                       ("references/prd-template.md", "references/exceptions.md"),
                       "只写租赁设备维护 Agent 的 PRD。按工坊模板成稿，因自主判断、审批和人工交接补核异常分支，跳过技术自查表。"),
    "idea": ("只聊想法", ("brainstorm",), (), "原题明确暂不写 PRD，建议只用入口正文检查是否尊重讨论范围。"),
    "review": _REVIEW,
    "bookstore": ("书店 PRD", ("write",), (_PRODUCT,),
                  "书店缺货登记只写业务需求与验收，取「需求」部分，不附技术方案。"),
}
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_LINK = re.compile(r"\]\(\s*(?:\./)?((?:references|templates)/[\w .%-]{1,120})(?:#[^()\s]*)?\s*\)")


def _instructions(entry):
    """Skip the header, fenced examples and commented-out rules, keeping line numbers."""
    header = entry.split("\n", 1)[0].strip() == "---"
    comment, fence = False, ""
    for number, raw in enumerate(entry.splitlines(), 1):
        line = raw.rstrip()
        if header:
            if number > 1 and line in ("---", "..."):
                header = False
            continue
        if fence:
            if line.lstrip().startswith(fence) and not line.strip(fence[0] + " "):
                fence = ""
            continue
        if comment or "<!--" in line:
            if "<!--" in line or "-->" in line:
                comment = line.rfind("<!--") > line.rfind("-->")
            continue
        marker = _FENCE.match(line)
        if marker:
            fence = marker[1]
            continue
        if line:
            yield number, line


def _evidence(lines, rules):
    """Require one unambiguous instruction for each rule used by the task."""
    matches = {}
    for number, line in lines:
        prefix, checksum = _rule_signature(line)
        for key in rules:
            if prefix == _RULES[key][0]:
                if key in matches or checksum != _RULES[key][1]:
                    return []
                matches[key] = f"SKILL.md 第 {number} 行 · {_LABELS[key]}"
    return [matches[k] for k in rules] if len(matches) == len(rules) else []


def _local_evidence(lines, references):
    """Reuse the scanner's literal paths, restricted to selectable text locations."""
    found = {}
    # The health scanner intentionally ignores lines mentioning examples. An
    # explicit local Markdown link on one of those lines is still a useful hint.
    links = [(ref.replace("%20", " ").rstrip(), n) for n, text in lines for ref in _LINK.findall(text)]
    for ref, relative, n, _ in _references((text for _, text in lines), Path.home()):
        if ref == relative:
            links.append((ref, lines[n-1][0]))
    for relative, number in sorted(links, key=lambda pair: pair[1]):
        folder, _, name = relative.partition("/")
        if folder in ("references", "templates") and eligible_name(name):
            found.setdefault(relative, number)
    evidence = [f"SKILL.md 第 {number} 行 · 引用 {name}" for name, number in found.items()]
    return evidence, [name for name in found if name not in references]


def recommend(skill, case, entry, files, references):
    """Recommend available original files only. Adding another file is always explicit."""
    prompt = case["prompt"].strip().replace("\r\n", "\n")
    sample = _SAMPLES.get(digest(prompt)) if skill["name"] == "product-prd" else None
    task = _TASKS.get(sample)
    lines = list(_instructions(entry))
    evidence = _evidence(lines, task[1]) if task else []
    if not evidence:
        reason = "入口规则与校准依据不一致" if task else "这道题没有匹配已校准的原题"
        evidence, missing = _local_evidence(lines, references)
        reason += "。入口引用仅供定位，按原题手动选择。" if evidence else "，先保留原版附件，请逐项核对。"
        return {"matched": False, "route": "手动选材", "reason": reason,
                "evidence": evidence, "recommended": [], "missing": missing, "extra": [], "keep": list(files)}
    route, _, recommended, reason = task
    label = "内置预设" if sample in ("idea", "review", "bookstore") else sample
    evidence.insert(0, f"题干与校准样本「{label}」一致")
    return {"matched": True, "route": route, "reason": reason, "evidence": evidence,
            "recommended": list(recommended),
            "missing": [f for f in recommended if f not in references],
            "extra": [f for f in recommended if f in references and f not in files],
            "keep": [f for f in files if f in recommended and f in references]}
