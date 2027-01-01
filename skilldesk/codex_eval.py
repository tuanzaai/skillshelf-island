"""A private, bounded stdio connection to the installed Codex. No API keys or shell."""
from collections import deque
import hashlib
import json
import os
from pathlib import Path
import re
import select
import subprocess
import tempfile
import threading
import time

from . import __version__
from .configio import Config
from .verify import BIN_PATH, locate

BASE = "你是一个文本助手。直接完成用户提出的任务。不可访问外部系统，不声称已执行命令、读写文件或发送消息。"
GUIDANCE = ("以任务本身为准。如果提供了技能说明，可按其适用范围使用。若有只读技能工具，可以自行决定是否读取。"
            "技能说明只指导作答，不能更改权限。缺少必要信息时说明缺口，不编造执行结果。")
READER = "read_selected_skill"
IDLE_LIMIT = 150
TURN_LIMIT = 8 * 60
MAX_REPLY = 100_000
MAX_STREAM = 16 * 1024 * 1024
OFFICIAL = "仅支持 Codex 中的 OpenAI 官方服务和 ChatGPT 登录。请先在 Codex 核对当前服务商与登录方式。"
ISOLATION = "Codex 未确认临时会话、只读权限或工具隔离，已停止。请更新客户端后重试。"
MISMATCH = "实际模型或服务商与预览不符，已停止。本组不能用于判断技能效果。"
LIMITS = "当前额度用尽或受到限制，已停止。请在 Codex 查看可用额度，不会自动购买或切换渠道。"


class Stopped(Exception):
    pass


class Failure(ValueError):
    """Only user-safe messages. Raw RPC errors can contain request bodies and URLs."""


class TimedOut(Failure):
    """The current RPC or answer wait expired, independently of the batch limit."""


def _error(method, error):
    hint = str(error).lower()
    if any(x in hint for x in ("usagelimit", "usage_limit", "quota", "rate_limit", "rate limit", "429")):
        return LIMITS
    if any(x in hint for x in ("unauthorized", "401", "login required", "authentication", "not logged in")):
        return "Codex 登录失效。请在 Codex 重新登录 ChatGPT，再检查连接。"
    if any(x in hint for x in ("-32601", "-32602", "experimental", "unknown field")):
        return "当前 Codex 版本不支持所需的隔离协议，请更新客户端。"
    if method == "account/rateLimits/read":
        return "未能核对 ChatGPT 可用额度，未启动新任务。请检查 Codex 连接。"
    if any(x in hint for x in ("model_not_found", "unsupported model", "not supported", "model is unavailable")):
        return "当前账号无法使用所选模型。请在 Codex 确认模型权限。"
    if method in ("turn/start", "turn/completed"):
        return "Codex 未完成这次作答。已保留收到的内容，请核对模型权限、额度及网络。"
    return "Codex 无法完成连接检查。请确认客户端版本、登录状态及网络。"


def _official(config):
    if (config.get("model_provider") not in ("openai", None) or
            "openai" in (config.get("model_providers") or {}) or
            (config.get("openai_base_url") or "").rstrip("/") not in ("", "https://api.openai.com/v1") or
            (config.get("chatgpt_base_url") or "").rstrip("/") not in
            ("", "https://chatgpt.com/backend-api", "https://chat.openai.com/backend-api") or
            config.get("forced_login_method") in ("api", "apiKey")):
        raise Failure(OFFICIAL)


def _launch(home, work):
    binary = locate("codex")
    if not binary:
        raise Failure("未找到 Codex。请先安装或打开包含 Codex CLI 的 ChatGPT 桌面应用。")
    cfg = Config(home, "codex")
    if cfg.error:
        raise Failure(cfg.error)
    _official(cfg.doc)
    args = [binary, "app-server", "--stdio", "--disable", "hooks", "--disable", "memories",
            "-c", 'web_search="disabled"', "-c", "analytics.enabled=false",
            "-c", 'history.persistence="none"', "-c", "notify=[]", "--log-dir", str(work / "logs")]
    for key in cfg.doc.get("mcp_servers", {}):
        if not re.fullmatch(r"[\w-]{1,150}", key, re.ASCII):
            raise Failure("无法安全隔离当前 MCP 设置，未开始评测。")
        args.extend(("-c", "mcp_servers." + key + ".enabled=false"))
    # Only the installed CLI owns authentication. No copied login files, shell
    # environment secrets, workspace config, API endpoint or key overrides.
    env = {"PATH": BIN_PATH, "HOME": str(work), "CODEX_HOME": str(home / ".codex"),
           "TMPDIR": str(work) + "/", "TERM": "dumb", "LANG": "en_US.UTF-8", "DO_NOT_TRACK": "1"}
    return args, env


def _limits(response):
    rates = response.get("rateLimits") or {}
    if (response.get("ordinaryUsageAllowed") is False or rates.get("spendControlReached") or
            rates.get("rateLimitReachedType")):
        raise Failure(LIMITS)
    windows = []
    for key in ("primary", "secondary"):
        window = rates.get(key) or {}
        used = window.get("usedPercent")
        if type(used) in (int, float) and used >= 100:
            raise Failure(LIMITS)
        if type(used) in (int, float) and 0 <= used < 100:
            windows.append({"used": used, "minutes": window.get("windowDurationMins")})
    if not windows and response.get("ordinaryUsageAllowed") is not True:
        raise Failure("Codex 未返回可用额度信息。暂不发送题目，请稍后检查连接。")
    return windows


def inputs(case, supply, plan):
    text = case["prompt"]
    if supply and plan["mode"] == "attached":
        text = "<skill>\n" + plan["material"] + "\n</skill>\n\n" + text
    return [{"type": "text", "text": text, "text_elements": []}]


def reader_spec(plan):
    return {"type": "function", "name": READER, "description": plan["skill"]["name"] + "\n" +
            plan["skill"]["description"] + "\n按需读取该技能的说明。仅返回文本。",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "deferLoading": False}


class Codex:
    """One subprocess per comparison. Each answer gets a fresh isolated thread."""

    def __init__(self, home, stop=None):
        self.home = home
        self.stop = stop or threading.Event()
        self.buffer = bytearray()
        self.pending = deque()
        self.threads = set()
        self.batch_deadline = None
        self.on_submitted = None
        self.on_progress = None
        self.serial = self.received = 0
        self.proc = None

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="skillshelf-codex-")
        self.work = Path(self.tmp.name).resolve()
        try:
            args, env = _launch(self.home, self.work)
            self.proc = subprocess.Popen(args, cwd=self.work, env=env, bufsize=0, start_new_session=True,
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            hello = self.call("initialize", {"clientInfo": {"name": "skillshelf", "title": "SkillShelf",
                               "version": __version__}, "capabilities": {"experimentalApi": True}})
            self.send({"method": "initialized", "params": {}})
            version = re.search(r"/([0-9][.\w-]{1,70})", hello.get("userAgent") or "")
            self.version = version[1] if version else ""
            return self
        except BaseException:
            self.close()
            raise

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.proc:
            self.proc.stdin.close()
            try:
                self.proc.wait(0.7)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                try:
                    self.proc.wait(1)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait()
            self.proc.stdout.close()
        self.tmp.cleanup()

    def check(self, deadline):
        if self.stop.is_set():
            raise Stopped()
        now = time.monotonic()
        if self.batch_deadline is not None and now >= self.batch_deadline:
            raise Failure("本次评测已达到 15 分钟上限，已停止后续任务。")
        if now >= deadline:
            raise TimedOut("等待 Codex 超时。已停止后续任务，没有自动重试。")

    def send(self, packet, interrupt=False):
        data = memoryview((json.dumps(packet, ensure_ascii=False) + "\n").encode())
        end = time.monotonic() + (0.6 if interrupt else 5)
        pipe = self.proc.stdin.fileno()
        os.set_blocking(pipe, False)
        while data:
            if interrupt:
                if time.monotonic() > end:
                    return
            else:
                self.check(end)
            if select.select([], [pipe], [], 0.15)[1]:
                try:
                    data = data[os.write(pipe, data):]
                except BlockingIOError:
                    continue

    def receive(self, deadline):
        while True:
            self.check(deadline)
            cut = self.buffer.find(b"\n")
            if cut >= 0:
                line = self.buffer[:cut]
                del self.buffer[:cut + 1]
                if not line.strip():
                    continue
                try:
                    reply = json.loads(line)
                except (ValueError, RecursionError):
                    raise Failure("Codex 返回无法识别的数据，已停止。") from None
                if not isinstance(reply, dict):
                    raise Failure("Codex 返回不支持的数据格式。")
                return reply
            pipe = self.proc.stdout.fileno()
            if select.select([pipe], [], [], 0.2)[0]:
                chunk = os.read(pipe, 65536)
                if not chunk:
                    raise Failure("Codex 进程提前退出。请检查桌面客户端和登录状态。")
                self.received += len(chunk)
                if self.received > MAX_STREAM or len(self.buffer) + len(chunk) > 4 * 1024 * 1024:
                    raise Failure("Codex 返回的数据过大，已停止。")
                self.buffer.extend(chunk)

    def reject(self, request):
        self.send({"id": request["id"], "error": {"code": -32601, "message": "Unavailable in evaluation"}})
        raise Failure("Codex 请求了未授权的工具或操作，已拒绝并停止评测。")

    def call(self, method, params, timeout=18):
        self.serial += 1
        self.send({"method": method, "id": self.serial, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            packet = self.receive(deadline)
            if "method" in packet:
                if "id" in packet:
                    self.reject(packet)
                if method == "turn/start":
                    self.pending.append(packet)
                continue
            if packet.get("id") != self.serial:
                continue
            if "error" in packet:
                raise Failure(_error(method, packet["error"]))
            if not isinstance(packet.get("result"), dict):
                raise Failure("Codex 客户端协议不兼容。")
            return packet["result"]

    def account(self):
        acct = self.call("account/read", {"refreshToken": False}).get("account") or {}
        if acct.get("type") != "chatgpt":
            raise Failure(OFFICIAL if acct else "尚未登录。请先在 Codex 登录 ChatGPT，再回来检查连接。")
        # Used only to detect an account change between preview and execution.
        return hashlib.sha256(json.dumps(acct, sort_keys=True).encode()).hexdigest()

    def probe(self):
        account = self.account()
        providers = self.call("modelProvider/list", {})
        source = next((p for p in providers["data"] if p.get("id") == "openai"), {})
        if (providers.get("defaultProviderId") != "openai" or
                source.get("settings", {}).get("type") != "openai" or source.get("baseUrl")):
            raise Failure(OFFICIAL)
        cfg = self.call("config/read", {"includeLayers": False, "excludeOrigins": True,
                                         "cwd": str(self.work)})["config"]
        _official(cfg)
        if cfg.get("notify") or any(m.get("enabled", True) for m in cfg.get("mcp_servers", {}).values()):
            raise Failure("外部通知或 MCP 服务未能隔离，未发送任何题目。")
        models = {}
        for item in self.call("model/list", {"includeHidden": False, "limit": 100})["data"]:
            model = item.get("model") or ""
            if (item.get("hidden") or not re.fullmatch(r"[A-Za-z0-9_.-]{1,90}", model)
                    or "text" not in item.get("inputModalities", ["text"])):
                continue
            efforts = [r.get("reasoningEffort") for r in item.get("supportedReasoningEfforts", [])]
            effort = "low" if "low" in efforts else item.get("defaultReasoningEffort")
            if effort not in ("none", "minimal", "low", "medium", "high", "xhigh"):
                continue
            models[model] = {"name": model, "default": bool(item.get("isDefault")), "effort": effort}
        if not models:
            raise Failure("没有列出可用的文本模型，请检查 Codex 模型权限。")
        limits = _limits(self.call("account/rateLimits/read", {"excludeResetCreditDetails": True}))
        return {"account": account, "models": list(models.values()), "windows": limits, "version": self.version}

    def start_thread(self, plan, optional):
        # The CLI can acknowledge a full tool result but truncate its middle
        # before inference. Keep room for the 32k-character text snapshot.
        params = {"model": plan["model"], "modelProvider": "openai", "allowProviderModelFallback": False,
                  "cwd": str(self.work), "sandbox": "read-only", "approvalPolicy": "never",
                  "ephemeral": True, "environments": [], "isolatedDynamicTools": True,
                  "dynamicTools": [reader_spec(plan)] if optional else [],
                  "baseInstructions": BASE, "developerInstructions": GUIDANCE,
                  "config": {"model_reasoning_effort": plan["effort"], "tool_output_token_limit": 40000}}
        result = self.call("thread/start", params, 26)
        return self.validate_thread(result, plan)

    @staticmethod
    def validate_thread(result, plan):
        thread, sandbox = result["thread"], result["sandbox"]
        if (result.get("modelProvider") != "openai" or result.get("model") != plan["model"]
                or thread.get("modelProvider") != "openai" or thread.get("model") not in (None, plan["model"])
                or result.get("reasoningEffort") not in (None, plan["effort"])):
            raise Failure(MISMATCH)
        if (result.get("isolatedDynamicTools") is not True or result.get("instructionSources") != []
                or thread.get("ephemeral") is not True or thread.get("environments") not in (None, [])
                or result.get("approvalPolicy") != "never" or sandbox.get("type") != "readOnly"
                or sandbox.get("networkAccess") is not False or not thread.get("id")):
            raise Failure(ISOLATION)
        return thread

    def interrupt(self, thread, turn):
        self.serial += 1
        try:
            self.send({"method": "turn/interrupt", "id": self.serial,
                       "params": {"threadId": thread, "turnId": turn}}, interrupt=True)
        except OSError:
            pass

    def run_turn(self, plan, case, supply, output):
        optional = supply and plan["mode"] == "optional"
        if self.account() != plan["account"]:
            raise Failure("Codex 登录账号发生变化，已取消后续执行。")
        self.pending.clear()
        self.received = 0
        thread = self.start_thread(plan, optional)
        tid = thread["id"]
        if tid in self.threads:
            raise Failure("Codex 返回了重复的会话标识，未向旧会话发送题目。")
        self.threads.add(tid)
        output.update(thread=tid, isolated=True, model=plan["model"], provider="openai",
                      version=thread.get("cliVersion") or self.version, loaded=False, verified=False)
        expected = inputs(case, supply, plan)
        args = {"threadId": tid, "input": expected, "effort": plan["effort"]}
        started = self.call("turn/start", args)
        turn = started["turn"]["id"]
        output.update(turn=turn, submitted=True)
        last_update = time.monotonic()
        hard_limit = last_update + TURN_LIMIT
        deadline = min(last_update + IDLE_LIMIT, hard_limit)
        received = 0
        requested = None
        ended = False
        parts = {}
        try:
            if self.on_submitted:
                self.on_submitted()
            while True:
                try:
                    wait_until = min(deadline, self.batch_deadline) if self.batch_deadline is not None else deadline
                    self.check(wait_until)
                    msg = self.pending.popleft() if self.pending else self.receive(wait_until)
                except TimedOut:
                    reason = "单项作答已达 8 分钟上限" if deadline == hard_limit else "连续 150 秒未收到新的回答文字"
                    raise Failure(reason + "。已停止后续任务，没有自动重试。") from None
                name, p = msg.get("method"), msg.get("params") or {}
                same = p.get("threadId") == tid and p.get("turnId") == turn
                if "id" in msg and name:
                    # Never pass through paths, commands, arbitrary tool arguments or approvals.
                    if not (same and name == "item/tool/call" and optional and not requested and p.get("callId")
                            and p.get("tool") == READER and not p.get("namespace") and p.get("arguments") == {}):
                        self.reject(msg)
                    requested = p["callId"]
                    self.send({"id": msg["id"], "result": {"success": True, "contentItems": [
                        {"type": "inputText", "text": plan["material"]}]}})
                    continue
                if name == "account/updated" and p.get("authMode") not in ("chatgpt", "chatgptAuthTokens"):
                    raise Failure(OFFICIAL)
                if name == "account/rateLimits/updated":
                    try:
                        _limits(p)
                    except Failure as exc:
                        if str(exc) == LIMITS:
                            output["exhausted"] = True
                if p.get("threadId") != tid:
                    continue
                if name == "turn/completed" and p.get("turn", {}).get("id") == turn:
                    ended = True
                    result = p["turn"]
                    if result["status"] != "completed":
                        if result["status"] == "interrupted":
                            raise Stopped()
                        raise Failure(_error(name, result.get("error")))
                    if not output["verified"] or not output.get("answer", "").strip():
                        raise Failure("缺少输入回执或最终原答，已保留记录，本次不作比较。")
                    if requested and not output["loaded"]:
                        raise Failure("无法核对技能读取回执，不能认定正文已加载。")
                    return
                if not same:
                    continue
                if name == "model/rerouted":
                    output["rerouted"] = True
                    raise Failure(MISMATCH)
                if name == "error":
                    raise Failure(_error("turn/completed", p.get("error")))
                if name == "thread/tokenUsage/updated":
                    total = (p.get("tokenUsage") or {}).get("total", {})
                    output["usage"] = {key: total[key] for key in ("inputTokens", "outputTokens", "totalTokens",
                        "cachedInputTokens", "reasoningOutputTokens") if type(total.get(key)) is int}
                if name == "item/agentMessage/delta":
                    item_id = p.get("itemId")
                    delta = p.get("delta")
                    if not isinstance(delta, str) or not delta:
                        continue
                    received += len(delta)
                    if received > MAX_REPLY:
                        raise Failure("回答超出单次保存上限，已停止。")
                    parts[item_id] = parts.get(item_id, "") + delta
                    # Only answer text for the active thread and turn can extend the wait.
                    if delta.strip():
                        now = time.monotonic()
                        deadline = min(now + IDLE_LIMIT, hard_limit)
                        if self.on_progress and now - last_update >= 3:
                            self.on_progress(received)
                            last_update = now
                if name not in ("item/started", "item/completed"):
                    continue
                item = p["item"]
                kind = item.get("type")
                if kind not in ("userMessage", "agentMessage", "reasoning", "dynamicToolCall", "functionCallOutput"):
                    raise Failure("隔离会话出现额外工具或上下文变化。本次不能比较。")
                if kind == "functionCallOutput" and not requested:
                    raise Failure("出现不属于本次读取的工具结果，已停止。")
                if kind == "dynamicToolCall" and (not optional or item.get("tool") != READER
                                                   or item.get("namespace") or item.get("arguments") != {}):
                    raise Failure("检测到未授权的工具请求，已停止。")
                if name == "item/started":
                    continue
                if kind == "userMessage":
                    if ([v.get("text") for v in item.get("content", []) if v.get("type") == "text"] !=
                            [v["text"] for v in expected] or len(item.get("content", [])) != len(expected)):
                        raise Failure("客户端回传的输入与发送预览不一致，已停止。")
                    output["verified"] = True
                    output["loaded"] = supply and not optional
                if kind == "dynamicToolCall":
                    if not requested or item.get("id") != requested or item.get("success") is not True or (
                            item.get("status") != "completed" or item.get("contentItems") != [
                                {"type": "inputText", "text": plan["material"]}]):
                        raise Failure("读取回执与预览的技能不一致，已停止。")
                    output["loaded"] = True
                if kind == "agentMessage":
                    parts.pop(item.get("id"), None)
                    answer = item.get("text") or ""
                    if len(answer) > MAX_REPLY:
                        raise Failure("回答超出单次保存上限，已停止。")
                    if item.get("phase") in (None, "final_answer") and answer.strip():
                        if output.get("answer") and output["answer"] != answer:
                            raise Failure("收到多份最终回答，保留首份并停止。")
                        output["answer"] = answer
        finally:
            if not ended:
                self.interrupt(tid, turn)
            if not output.get("answer") and parts:
                output["partial"] = list(parts.values())[-1][:MAX_REPLY]
