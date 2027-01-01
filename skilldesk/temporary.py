"""Plan a temporary addition. Actual writes always use Switchboard's normal preview."""
from collections import defaultdict


def additions(items, states, agent, selected):
    """Follow declared dependencies by name, without enabling unrelated siblings."""
    pool = defaultdict(list)
    for item in items:
        if item["kind"] == "skill" and item["scope"] == "user":
            state = states.get(item["id"], {}).get(agent, {})
            if state and state["state"] != "shadowed":
                pool[item["name"]].append(item)
    changes, members, queue = [], [], [selected]
    seen = set()
    while queue:
        item = queue.pop()
        key = item["id"]
        if key in seen:
            continue
        seen.add(key)
        state = states.get(key, {}).get(agent, {})
        if item not in pool[item["name"]] or not state.get("writable"):
            raise ValueError("该入口无法临时启用，请检查个人设置或同名版本。")
        enabled = next((v for v in state["options"] if v != "off"), None)
        if not enabled or state["state"] not in ("on", "off", "manual", "name-only"):
            raise ValueError("无法确认依赖状态，请先检查技能库。")
        if state["state"] == "off":
            changes.append({"agent": agent, "id": key, "state": enabled})
        elif key == selected["id"]:
            raise ValueError("这个技能已经启用，无需临时打开。")
        members.append({"id": key, "name": item["name"], "hash": item["hash"],
                        "added": state["state"] == "off", "mode": enabled if state["state"] == "off" else state["state"]})
        for name in item.get("requiredSkills", []):
            candidates = pool.get(name, [])
            if len(candidates) != 1:
                raise ValueError(f"依赖 {name} 缺失或有同名副本，暂时无法自动选择。")
            queue.append(candidates[0])
    return changes, {"action": "start", "agent": agent, "members": members}


def removals(items, states, session):
    """Do not roll back a new file, a changed mode, or a now-shared dependency."""
    agent = session["agent"]
    current = {x["id"]: x for x in items}
    changes = []
    for member in session["members"]:
        if not member["added"]:
            continue
        key = member["id"]
        item = current.get(key)
        state = states.get(key, {}).get(agent, {})
        if (not item or not state.get("writable") or item["hash"] != member["hash"]
                or item["name"] != member["name"] or state["state"] != member["mode"]):
            raise ValueError("临时入口已变化，已停止恢复。请刷新后核对，或保留当前设置。")
        changes.append({"agent": agent, "id": key, "state": "off"})
    return changes, {"action": "end", "agent": agent, "start": session["id"]}
