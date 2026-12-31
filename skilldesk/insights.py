"""Lightweight local catalog estimates and explainable, non-destructive overlap detection."""

from collections import Counter, defaultdict
from math import ceil, log, sqrt
from pathlib import Path
import re
from unicodedata import normalize

from .activity import read_activity


# No tokenizer downloads or third-party APIs. Separate metadata from SKILL.md body.
_PIECES = re.compile(r"[a-zA-Z]+|[0-9]{1,3}|[^\s]")
_WORDS = re.compile(r"[\u3400-\u9fff]+|[a-z][a-z0-9]+")
_REDIRECT = re.compile(r"(?:统一交由|转交给|转由|delegate to|forward to)\s+[$\x60]?([a-z][a-z0-9_-]{1,63})")
_COMMON = set(
    "use uses using user when ask asks this that the for and with are you from into "
    "your can skill skills agent agents tool tools support supported supports should "
    "用于 支持 帮助 使用 用户 一个 可以 自动 进行 提供 通过 场景 需要 技能 适用 触发".split()
)
_SCOPE = {"user": 0, "project": 1, "source": 2}


def _tokens(text):
    """Approximate tokens in short index lines, not full requests or paid amounts."""
    count = 0.0
    for part in _PIECES.findall(text):
        if part.isascii():
            count += ceil(len(part) / 6) if part.isalnum() else 0.85
        else:
            count += 1.8 if ord(part) > 0xFFFF else 0.85
    return round(count)


def _costs(skill, states):
    name = skill["name"]
    description = skill.get("description") or ""
    # A compact path represents the root alias clients may use in their listing.
    path = next(
        (entry["path"] for entry in skill.get("entries", []) if "codex" in entry["agents"]),
        skill["path"],
    )
    codex_line = f"- {name}: (file: r0/{Path(path).parent.name}/SKILL.md)"
    if not states.get("codex", {}).get("omitDescriptions", True):
        codex_line += " " + description
    return {
        "codex": _tokens(codex_line),
        "claude": _tokens(f"- {name}: {description[:1536]}"),
        "claudeNameOnly": _tokens(f"- {name}"),
        "gemini": _tokens(f"- {name}: {description}"),
    }


def _terms(text):
    """Word features for Latin text, overlapping bigrams for unsegmented Chinese."""
    for word in _WORDS.findall(normalize("NFKC", text).casefold()):
        if word.isascii():
            if word not in _COMMON:
                yield word
        else:
            for i in range(len(word) - 1):
                pair = word[i:i + 2]
                if pair not in _COMMON:
                    yield pair


def _similar(skills, limit=100):
    # Compare one representative per name + description; repeated project installs
    # must not dominate term frequencies or generate many copies of one suggestion.
    docs = {}
    for skill in sorted(skills, key=lambda s: (_SCOPE.get(s["scope"], 3), s["id"])):
        if skill["scope"] not in _SCOPE:
            continue
        name = skill["name"].strip().casefold()
        desc = " ".join((skill.get("description") or "").casefold().split())
        docs.setdefault((name, desc), skill)
    if len(docs) < 2:
        return []

    records = list(docs.values())
    labels = list(docs)
    terms = []
    frequencies = Counter()
    for name, desc in labels:
        words = set(_terms(desc))
        words.update(_terms(name))
        terms.append(words)
        frequencies.update(words)

    # IDF downweights shared boilerplate; skip near-universal terms in large
    # catalogs to avoid comparing all pairs that share one vendor prefix.
    weights = {
        token: (1 + log((1 + len(docs)) / (1 + frequency))) ** 2
        for token, frequency in frequencies.items()
        if frequency <= min(160, max(100, len(docs) * 0.4))
    }
    norms = [sqrt(sum(weights.get(term, 0) for term in words)) for words in terms]
    postings = defaultdict(list)
    exact = {}
    candidates = {}
    redirects = [_REDIRECT.search(desc) for _, desc in labels]

    def rank(pair):
        return -pair["score"], pair["a"], pair["b"]

    for i, (name, desc) in enumerate(labels):
        overlap = defaultdict(float)
        shared = Counter()
        for token in terms[i]:
            if token not in weights:
                continue
            for j in postings[token]:
                overlap[j] += weights[token]
                shared[j] += 1
            postings[token].append(i)

        if len(desc) >= 8:
            match = exact.setdefault(desc, i)
            if match != i:
                overlap.setdefault(match, 0)
        for j, dot in overlap.items():
            other_name, other_desc = labels[j]
            if name == other_name:
                continue
            if desc == other_desc and len(desc) >= 8:
                score, reason = 1.0, "名称不同，用途说明相同"
            else:
                if shared[j] < 2:
                    continue
                score = min(0.99, dot / (norms[i] * norms[j]))
                if score < 0.42:
                    continue
                reason = f"名称和用途中有 {shared[j]} 个相同词组"
            if redirects[i] and redirects[j] and redirects[i][1] == redirects[j][1]:
                reason = f"都转交给 {redirects[i][1]} 处理，可能是特意保留的独立入口"
            key = tuple(sorted((name, other_name)))
            old = candidates.get(key)
            if old is None or score > old["score"]:
                candidates[key] = {
                    "a": records[j]["id"], "b": records[i]["id"],
                    "score": round(score, 3), "reason": reason,
                }
        if len(candidates) > 4 * limit:
            candidates = dict(sorted(candidates.items(), key=lambda kv: rank(kv[1]))[:limit])
    return sorted(candidates.values(), key=rank)[:limit]


def analyze(home: Path, items: list, states: dict, include_activity=True):
    """Return local evidence, not administrative state or an execution verdict."""
    skills = [item for item in items if item.get("kind") == "skill"]
    usage, coverage, warnings = read_activity(Path(home), skills, include_activity)
    costs = {s["id"]: _costs(s, states.get(s["id"], {})) for s in skills}
    return {
        "usage": usage,
        "coverage": coverage,
        "similar": _similar(skills),
        "costs": costs,
        "method": (
            "按中英文词长估算启用时的目录开销。Codex 按名称、短路径和描述设置，"
            "Claude Code 与 Gemini CLI 按名称及描述。未计正文、系统提示、目录截断或缓存，"
            "实际上下文和计费以平台为准。"
        ),
        "warnings": warnings,
    }
