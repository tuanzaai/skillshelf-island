"""Confirmed replacement of one personal entry. Never touch switches, scripts or references."""
import base64
import difflib
import hashlib
import json
from pathlib import Path
import secrets
import time

from .catalog import atomic_json, now
from .configio import File, read, replace
from .discovery import _USER_ROOTS
from .scan import _skill_metadata, _small_read

CONFLICT = "当前文件和已记录版本不一致。为保护其他编辑，已停止写入。"
PERSONAL = "此处只替换个人目录里独立安装的 SKILL.md。项目、系统、插件和链接入口可在副本里试改。"


def _encode(body, before):
    if b"\r\n" in before:
        body = body.replace("\r\n", "\n").replace("\n", "\r\n")
    return (b"\xef\xbb\xbf" if before.startswith(b"\xef\xbb\xbf") else b"") + body.encode()


class Installer:
    def __init__(self, catalog, copies):
        self.catalog, self.copies = catalog, copies
        self.pending = None

    def _target(self, obj):
        with self.catalog.lock:
            if not self.catalog.cache:
                self.catalog.snapshot()
            item = self.catalog._item(obj["skill"]["id"])
            path = Path(item["path"])
            roots = {self.catalog.home / root for root in _USER_ROOTS}
            if (item["kind"] != "skill" or item["scope"] != "user" or path.name != "SKILL.md"
                    or str(path) != obj["skill"]["path"] or path.parent.parent not in roots
                    or path.resolve(strict=True) != path or path.parent.name.startswith(".")
                    or not any(not e["link"] and e["path"] == str(path) and e["scope"] == "user"
                               for e in item["entries"])):
                raise ValueError(PERSONAL)
            current = read(path)
            if not current.data:
                raise ValueError(CONFLICT)
            return path, current

    def restriction(self, obj):
        try:
            _, current = self._target(obj)
            if obj["status"] == "draft" and current.data.decode("utf-8-sig") != obj["original"]:
                return "原件已变更或副本含脱敏处理，不能直接替换。"
            if "•••" in obj["body"] or "•••" in obj["original"]:
                return "副本含脱敏占位，不能替换原文件。"
        except (OSError, ValueError):
            return PERSONAL
        return ""

    def state(self, obj):
        # Infer interrupted commits from the exact file and permission fingerprint.
        if not obj.get("transaction") or obj["status"] == "restored":
            return obj["status"]
        try:
            _, current = self._target(obj)
        except (OSError, ValueError):
            return "conflict"
        tx = obj["transaction"]
        if current.digest == tx["after"]:
            return "applied"
        if current.digest == tx["before"]:
            return "restored"
        return "conflict"

    def backup(self, obj):
        parent = self.copies.root / "backups"
        if parent.is_symlink():
            raise ValueError("备份目录不能是链接。")
        return parent / (self.copies.path(obj["id"]).name)

    def _review_evidence(self, obj, report, warnings):
        # Only the selected report authorizes replacement. For the remaining
        # questions, use the same verified per-question results as the editor.
        reviews = {v["index"]: (report["id"], case.get("review"))
                   for v, case in zip(report["pair"]["variants"], report["cases"])}
        if len(reviews) == len(obj["cases"]):
            return reviews
        warnings.append(f"用于本次确认的报告仅覆盖 {len(reviews)} / {len(obj['cases'])} 道题。")
        entries = [{"changed": i not in reviews} for i in range(len(obj["cases"]))]
        self.copies._coverage(obj, entries)
        for i, entry in enumerate(entries):
            proof = entry.get("tested")
            if not proof:
                continue
            verdict = proof["review"]
            reviews[i] = (proof["id"], verdict)
            if verdict in ("better", "same"):
                continue
            label = ("原版更好" if verdict == "worse" else
                     "无法判断" if verdict == "invalid" else "待人工复核")
            case = obj["cases"][i]
            extra = "这道题还调整了附件，效果不能只归因于正文。" if case["keep"] != obj["files"] else ""
            warnings.append(f"同版其他报告中，第 {i+1} 题「{case['name']}」为「{label}」。{extra}请核对该题的复测记录。")
        return reviews

    def _operation(self, obj, action, report_id):
        if self.catalog.demo or self.catalog.read_only:
            raise ValueError("演示库和只读模式不允许替换或恢复安装文件。")
        path, current = self._target(obj)
        backup = self.backup(obj)
        warnings, reviews = [], {}
        with self.catalog.lock:
            routes = self.catalog._item(obj["skill"]["id"])["entries"]
            agents = sorted({a for entry in routes for a in entry["agents"]})
        if len(agents) > 1 or len(routes) > 1:
            warnings.append("多个入口指向同一文件。可能同时影响 " + "、".join(agents) + "，请确认共享范围。")
        if action == "apply":
            if obj["status"] != "draft" or obj.get("transaction"):
                raise ValueError("这份副本已经应用过。")
            note = self.restriction(obj)
            if note:
                raise ValueError(note)
            self.copies.fresh(obj)
            if hashlib.sha256(current.data).hexdigest() != obj["skill"]["hash"]:
                raise ValueError(CONFLICT)
            target = File(_encode(obj["body"], current.data), current.mode)
            if target == current:
                raise ValueError("只调整参考资料时无需替换文件。可将方案标为常用。")
            report = self.copies.tested(obj, report_id)
            reviews = self._review_evidence(obj, report, warnings)
            if any(v["files"] != obj["files"] for v in report["pair"]["variants"]):
                warnings.append("复测同时调整了附件和正文，效果不能只归因于正文。这里只替换 SKILL.md。")
            if any(c.get("review") in ("worse", "invalid") for c in report["cases"]):
                warnings.append("这版有题目被标记为变差或无法判断，请先复核。")
            if any(not c.get("review") for c in report["cases"]):
                warnings.append("仍有题目未记录人工判断，请对照原答后再决定。")
            meta = _skill_metadata(path, obj["body"], self.catalog.home, [], [256])
            if not meta["valid"] or meta["name"] != obj["skill"]["name"]:
                raise ValueError("副本的入口信息已改变，请重新核对。")
            issues = meta["diagnostics"]
            warnings.extend(v["title"] + " · " + v["evidence"] for v in issues[:4])
        elif action == "restore" and self.state(obj) == "applied":
            tx = obj["transaction"]
            saved = json.loads(_small_read(backup, 1024 * 1024)[0])
            target = File(base64.b64decode(saved["bytes"], validate=True), saved["mode"])
            if (saved["id"] != obj["id"] or saved["path"] != str(path) or target.digest != tx["before"]
                    or current.digest != tx["after"] or hashlib.sha256(target.data).hexdigest() != obj["skill"]["hash"]):
                raise ValueError(CONFLICT)
        else:
            raise ValueError(CONFLICT)
        return path, current, target, backup, warnings, reviews

    def prepare(self, data):
        self.pending = None
        obj = self.copies.checked(data)
        action, run = data.get("operation"), data.get("reportId")
        path, current, target, backup, warnings, reviews = self._operation(obj, action, run)
        diff = "\n".join(difflib.unified_diff(current.data.decode("utf-8-sig").splitlines(),
                         target.data.decode("utf-8-sig").splitlines(), fromfile="磁盘原件",
                         tofile="恢复版本" if action == "restore" else "复测副本", n=3, lineterm=""))
        if not diff:
            raise ValueError("没有需要写入的正文差异。")
        token = secrets.token_urlsafe(26)
        self.pending = (token, time.monotonic()+300, dict(data), current, target, warnings, reviews)
        return {"token": token, "operation": action, "path": str(path), "backup": str(backup),
                "diff": diff, "warnings": warnings, "before": current.digest, "after": target.digest}

    def cancel(self, data):
        if self.pending and data.get("token") == self.pending[0]:
            self.pending = None
        return {"cancelled": True}

    def confirm(self, data):
        pending, self.pending = self.pending, None
        if (not pending or set(data) != {"token", "confirm"} or data["confirm"] is not True or
                not isinstance(data["token"], str) or not data["token"].isascii()
                or time.monotonic() >= pending[1] or not secrets.compare_digest(data["token"], pending[0])):
            raise ValueError("确认已失效，请重新预览文件差异。")
        _, _, request, before, after, prior_warnings, prior_reviews = pending
        obj = self.copies.checked(request)
        action = request["operation"]
        path, current, target, backup, warnings, reviews = self._operation(obj, action, request.get("reportId"))
        if reviews != prior_reviews:
            raise ValueError("复测记录或人工判断已更新，请重新预览文件差异。")
        if before != current or after != target or warnings != prior_warnings:
            raise ValueError(CONFLICT)
        if action == "apply":
            if backup.exists() or backup.is_symlink():
                raise ValueError("备份已存在，请先核对历史版本。")
            raw = {"id": obj["id"], "path": str(path), "mode": current.mode,
                   "bytes": base64.b64encode(current.data).decode("ascii"), "saved": now()}
            atomic_json(backup, raw)
            if json.loads(_small_read(backup, 1024 * 1024)[0]) != raw:
                raise ValueError("未能核对备份，原件未修改。")
            obj.update(status="applying", transaction={"before": current.digest, "after": target.digest,
                       "reportId": request["reportId"], "at": now()})
            obj.pop("pinned", None)
            self.copies.save(obj)
        # Shared with switch management: no-follow directory fd, fsync, final equality check, atomic rename.
        replace(path, current, target)
        with self.catalog.lock:
            self.catalog.cache = self.catalog.pending = None
        if read(path) != target:
            raise ValueError("写入后未能核对内容，请保留备份并查看文件。")
        obj["status"] = "applied" if action == "apply" else "restored"
        self.copies.save(obj)
        return self.copies.view(obj)
