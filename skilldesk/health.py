"""Local, read-only health findings. Separate files, personal settings and runtime evidence."""
from collections import defaultdict, deque

ACTIVE = {"on", "manual", "name-only"}
MANAGED = ("codex", "claude", "gemini")


def finding(code, category, title, evidence, hint, *, agent="", level="problem", related=""):
    row = dict(code=code, category=category, level=level, title=title, evidence=evidence, hint=hint)
    if agent:
        row["agent"] = agent
    if related:
        row["related"] = related
    return row


def _tools(item, missing):
    for name in item.get("requiredTools", []):
        reason = missing.get(name)
        if reason == "permission":
            yield finding("tool-access", "access", "找到了命令，但无法执行", name,
                          "核对工具位置和执行权限。其他终端或 Agent 可能使用不同的命令路径。", level="review")
        elif reason == "missing":
            yield finding("tool", "tool", "常用目录未找到所需命令", name,
                          "在实际使用的客户端环境中核对安装位置和 PATH。自定义目录或虚拟环境可能已安装。", level="review")
        elif reason:
            yield finding("tool-skipped", "tool", "所需命令尚未检查", name,
                          "演示库不访问本机工具。" if reason == "sample" else "工具数量达到检查上限，请缩小扫描范围。",
                          level="review")
    if item["checks"].get("environment"):
        yield finding("env", "access", "需要核对运行环境", "技能声明了必需的环境变量。",
                      "在运行它的客户端中确认变量已配置。体检没有读取变量值或验证账号。", level="review")


def _restriction(agent, state):
    restriction = state.get("restriction")
    if restriction:
        return finding(restriction, "access", "调用受到策略限制" if restriction == "policy" else "没有可用的调用方式",
                       state["reason"], "请核对客户端策略和技能声明。保留有意设置的权限限制。", agent=agent)
    if state["state"] in ("unknown", "shadowed", "broken"):
        return finding("state", "entry", "入口状态待核对", state["reason"],
                       "检查同名入口和个人配置，再核对客户端实际列出的清单。", agent=agent, level="review")


def _key(agent, name):
    return name.lower() if agent == "gemini" else name


def _cycles(dependants):
    """Find the actual members of a dependency cycle without recursion or chain limits."""
    edges = defaultdict(list)
    for parent, children in dependants.items():
        for child in children:
            edges[child].append(parent)
    walked, order = set(), []
    for start in edges:
        if start in walked:
            continue
        stack = [(start, False)]
        while stack:
            node, done = stack.pop()
            if done:
                order.append(node)
            elif node not in walked:
                walked.add(node)
                stack.append((node, True))
                stack.extend((p, False) for p in edges.get(node, ()))
    for start in reversed(order):
        if start not in walked:
            continue
        group, stack = set(), [start]
        while stack:
            node = stack.pop()
            if node in walked:
                walked.remove(node)
                group.add(node)
                stack.extend(dependants.get(node, ()))
        if len(group) > 1:
            for node in group:
                yield node, next(p for p in edges[node] if p in group)


def _dependencies(agent, registry, states, report):
    """Only personal entries of this client can satisfy a personal dependency.

    Resolve one unambiguous active target at each edge. A reverse walk marks
    transitive blockers once per skill, including for graphs with loops.
    """
    by_name, dependants = defaultdict(list), defaultdict(list)
    clients = {x["id"]: x for x in registry if agent in states.get(x["id"], {})
               and any(e["scope"] == "user" and agent in e["agents"] for e in x["entries"])}
    for key, item in clients.items():
        by_name[_key(agent, item["name"])].append(key)
    for key, item in clients.items():
        current = states[key][agent]
        if current.get("configurationUnavailable"):
            continue
        restricted = _restriction(agent, current)
        if restricted and not (current["state"] == "broken" and not item["valid"]):
            report[key].append(restricted)
        for name in item.get("requiredSkills", []):
            entries = by_name[_key(agent, name)]
            active = [k for k in entries if states[k][agent]["state"] in ACTIVE]
            if len(active) == 1 and key != active[0]:
                dependants[active[0]].append(key)
                continue
            level, related = "review", entries[0] if len(entries) == 1 else ""
            if not entries:
                code, title = "dependency-missing", "该平台缺少个人依赖入口"
                hint = "先核对项目或插件是否提供该依赖。其他平台的同名文件不能证明这里可用。"
            elif len(entries) == 1 and entries[0] == key:
                code, title, related = "self", "依赖指向了自己", ""
                hint = "核对文件头 requires.skills 的名称，避免循环调用。"
            elif all(states[k][agent]["state"] == "off" for k in entries):
                code, title, level = "dependency-off", "依赖技能已关闭", "problem"
                hint = "检查该平台上的个人依赖。需要使用时，可先预览启用依赖，再重新体检。"
            else:
                code, title = "dependency-unclear", "无法确定依赖入口"
                hint = "核对同名副本、权限及可用状态，确认实际加载的版本。"
            report[key].append(finding(code, "dependency", title, name, hint,
                                       agent=agent, level=level, related=related))

    for key, parent in _cycles(dependants):
        report[key].append(finding("cycle", "dependency", "技能依赖形成循环",
                                   clients[parent]["name"], "沿依赖逐项检查 requires.skills，确认是否需要相互引用。",
                                   agent=agent, level="review", related=parent))

    def blocked(key):
        return any(v["level"] == "problem" and v.get("agent", agent) == agent for v in report.get(key, ()))

    queue = deque(k for k in clients if blocked(k))
    # Jump to the nearest original problem even if the user entered through a long chain.
    source = {key: key for key in queue}
    while queue:
        parent = queue.popleft()
        for key in dependants[parent]:
            if key in source:
                continue
            origin = source[key] = source[parent]
            via = clients[parent]["name"]
            if origin != parent:
                via += " 间接依赖 " + clients[origin]["name"]
            report[key].append(finding("dependency-chain", "dependency", "依赖项有本地异常",
                                       via, "先处理依赖源头的问题，再重新体检。",
                                       agent=agent, related=origin))
            if states[key][agent]["state"] in ACTIVE:
                queue.append(key)


def diagnose(items, states, file_findings, missing_tools):
    """Combine immutable scan evidence with the latest settings after apply/undo."""
    result = defaultdict(list)
    personal = []
    for item in items:
        if item["kind"] != "skill":
            continue
        key = item["id"]
        for issue in file_findings.get(key, ()):
            if issue.get("agent") and issue["agent"] not in states.get(key, {}) and item["scope"] == "user":
                continue
            if item["scope"] in ("system", "plugin", "market") and issue["category"] in ("resource", "access"):
                # Packages can describe commands relative to a user's project.
                issue = {**issue, "level": "review", "hint": "此处可能是工作区示例，请先在原文确认路径基准。"}
            result[key].append(issue)
        for note in _tools(item, missing_tools):
            result[key].append(note)
        if item["scope"] == "user":
            personal.append(item)
    for agent in MANAGED:
        _dependencies(agent, personal, states, result)
    return {key: sorted(values, key=lambda i: i["level"]) for key, values in result.items() if values}
