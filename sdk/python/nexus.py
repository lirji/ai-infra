"""NexusAI 后端聊天客户端。地址和凭据由应用配置，固定单次提交，断流后按键查询。"""
import http.client
import json
import re
from urllib.parse import urlsplit

KEY = re.compile(r"[a-zA-Z0-9._:-]{1,128}")
PARAMS = {"model", "user", "max_tokens", "messages", "tools", "response_format", "stream", "stream_options"}


def _known(cap):
    # 旧网关缺版本可沿用原调用路径，但不足以证明升级兼容。
    return (isinstance(cap, dict) and type(cap.get("id")) is str and bool(cap["id"])
            and type(cap.get("task")) is str and bool(cap["task"])
            and all(type(cap.get(k)) is bool for k in ("stream","tools"))
            and all(type(cap.get(k)) is int and 1 <= cap[k] <= 2147483647
                    for k in ("maxOutputTokens","maxBodyBytes","maxUserBytes")))


def validate(cap, req):
    if not _known(cap) or type(cap.get("protocolVersion",1)) is not int or cap.get("protocolVersion",1)!=1:
        raise ValueError("CAPABILITY")
    if req.keys() - PARAMS or cap["task"] != "chat" or req["model"] != cap["id"]:
        raise ValueError("UNSUPPORTED")
    user = req.get("user", "")
    if type(user) is not str or len(user.encode()) > min(128, cap["maxUserBytes"]):
        raise ValueError("USER")
    n = req.get("max_tokens", 128)
    if type(n) is not int or not 1 <= n <= cap["maxOutputTokens"]:
        raise ValueError("TOKENS")
    stream = req.get("stream", False)
    if type(stream) is not bool or (stream and cap["stream"] is not True):
        raise ValueError("STREAM")
    if "stream_options" in req and (not stream or req["stream_options"] != {"include_usage": True}):
        raise ValueError("STREAM_OPTIONS")
    if "tools" in req and (cap["tools"] is not True or not isinstance(req["tools"], list) or not req["tools"]):
        raise ValueError("TOOLS")
    if not isinstance(req["messages"], list) or not req["messages"]:
        raise ValueError("MESSAGES")
    pending = set()
    for message in req["messages"]:
        if message["role"] == "tool":
            if message["tool_call_id"] not in pending:
                raise ValueError("ORPHAN_TOOL")
            pending.remove(message["tool_call_id"])
        elif pending:
            raise ValueError("MISSING_TOOL")
        elif "tool_calls" in message:
            calls = message["tool_calls"]
            pending = {c["id"] for c in calls}
            if message["role"] != "assistant" or not cap["tools"] or len(pending) != len(calls):
                raise ValueError("TOOL_CALLS")
    if pending:
        raise ValueError("MISSING_TOOL")
    raw = json.dumps(req, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(raw) > cap["maxBodyBytes"]:
        raise ValueError("BODY")
    return raw


class Client:
    def __init__(self, origin, project, key, timeout=20):
        uri = urlsplit(origin)
        if uri.scheme != "https" and not (uri.scheme == "http" and uri.hostname in ("127.0.0.1", "::1")):
            raise ValueError("HTTPS_REQUIRED")
        if not uri.hostname or uri.username or uri.path not in ("", "/") or uri.query or uri.fragment:
            raise ValueError("ORIGIN")
        if type(project) is not int or project < 1 or not key:
            raise ValueError("IDENTITY")
        self.uri, self.project, self.key, self.timeout = uri, project, key, timeout

    def _send(self, path, operation=None, raw=None, receive=None):
        headers = {"Authorization": "Bearer " + self.key, "X-Expected-Project": str(self.project),
                   "Content-Type": "application/json"}
        if operation is not None:
            if not KEY.fullmatch(operation):
                raise ValueError("OPERATION")
            headers["Idempotency-Key"] = operation
        uri = self.uri
        cls = http.client.HTTPSConnection if uri.scheme == "https" else http.client.HTTPConnection
        conn = cls(uri.hostname, uri.port, timeout=self.timeout)
        try:
            conn.request("POST" if raw is not None else "GET", "/v1/" + path, raw, headers)
            res = conn.getresponse()
            result = dict(status=res.status, requestId=res.getheader("X-Original-Request-Id") or res.getheader("X-Request-Id"),
                          model=res.getheader("X-Nexus-Model"), revision=res.getheader("X-Route-Revision"))
            if res.status != 200:
                return dict(result, state="PENDING" if res.status in (404,409) or res.status >= 500 else "REJECTED")
            if receive is None:
                body = res.read(8388609)
                if len(body) > 8388608:
                    return dict(result, state="PENDING")
                data = json.loads(body)
                state = data.get("status") if path.startswith("requests/") else "RECEIVED"
                return dict(result, data=data, state="PENDING" if state in (None, "UNKNOWN", "UNCONFIRMED") else state)
            size = 0
            while line := res.readline(1048577):
                size += len(line)
                if size > 8388608 or len(line) > 1048576:
                    break
                if not line.startswith(b"data:"):
                    continue
                payload = line[5:].strip()
                if payload == b"[DONE]":
                    return dict(result, state="RECEIVED")
                chunk = json.loads(payload)
                if "error" in chunk:
                    break
                if chunk.get("usage") is not None:
                    result["usage"] = chunk["usage"]
                if receive(chunk) is False:
                    return dict(result, state="CANCELED")
            return dict(result, state="PENDING")
        except (OSError, http.client.HTTPException, ValueError, RecursionError):
            return dict(state="PENDING")
        finally:
            conn.close()

    def discover(self):
        return self._send("capabilities")

    def chat(self, capability, request, operation, receive=None):
        if not operation or bool(request.get("stream")) != (receive is not None):
            raise ValueError("OPERATION_OR_RECEIVER")
        return self._send("chat/completions", operation, validate(capability, request), receive)

    def lookup(self, operation, request_id=None):
        if request_id is not None and not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", request_id):
            raise ValueError("REQUEST_ID")
        return self._send("requests/" + (request_id or "by-key"), operation)


def estimate(tokens, output_limit, rate, extra_nano=0):
    """仅计算给定分词结果下的纳美元上界。单价以每百万 Token 纳美元表示。"""
    if rate is None:
        return {"state":"UNKNOWN"}
    quantities=(tokens,output_limit,rate["input"],rate["output"],extra_nano)
    if not rate["revision"] or not all(type(n) is int and n>=0 for n in quantities):
        raise ValueError("RATE")
    value=(tokens*rate["input"] + output_limit*rate["output"] + 999999)//1000000
    return {"state":"ESTIMATED","revision":rate["revision"],"nanoUsd":str(value+extra_nano)}


def check_migration(old, new, fixtures):
    """旧版不支持的输入无法证明兼容，返回未验证。"""
    if not fixtures or any(not _known(c) or type(c.get("protocolVersion")) is not int for c in (old,new)):
        return "UNVERIFIED"
    for cap,state in ((old,"UNVERIFIED"),(new,"BLOCKED")):
        for req in fixtures:
            try:
                validate(cap,req)
            except (TypeError, ValueError, KeyError):
                return state
    return "COMPATIBLE"
