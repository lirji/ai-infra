"""跨应用核对推理事件与网关计量。仅发 GET，缺失金额、未知终态和重复回执均阻止放量。"""
import argparse
import hashlib
import http.client
import json
import os
import re
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from business_gate import UUID, measured, require


def read_events(folder):
    events = []
    files = list(folder.glob("*.json"))
    for child in folder.iterdir():
        require(not child.is_symlink(), "事件目录不能使用链接")
        if child.is_dir():
            files.extend(child.glob("*.json"))
    for file in sorted(files):
        require(not file.is_symlink() and file.stat().st_size <= 16384, "异常事件文件")
        row = json.loads(file.read_text())
        require(row["key"] == file.stem and UUID.fullmatch(file.stem), "操作号不匹配")
        events.append(row)
    require(events, "没有推理事件")
    return events


def get(base, path, headers):
    """目标来自操作员配置。禁止重定向、代理和明文跨机传输，不接受事件内提供的地址。"""
    u = urlsplit(base)
    require(u.hostname and not u.username and not u.password and not u.query and not u.fragment
            and (u.scheme == "https" or u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1", "::1")),
            "仅接受 HTTPS 或本机回环地址")
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    conn = cls(u.hostname, u.port, timeout=6)
    try:
        conn.request("GET", u.path.rstrip("/") + path, headers=headers)
        response = conn.getresponse()
        raw = response.read(8_388_609)
        require(response.status == 200 and len(raw) <= 8_388_608, "只读查询未确认")
        return json.loads(raw, parse_float=Decimal)
    finally:
        conn.close()


def recover(event, url, bindings):
    """按受信任的应用名、租户指纹及阶段取原凭据。轮换后查询不可见则维持待核。"""
    found = {}
    for line in bindings.read_text().splitlines():
        if not line.strip():
            continue
        tenant, project, key, *alias = line.split("\t")
        if hashlib.sha256(tenant.encode()).hexdigest() != event["tenant"]:
            continue
        name = alias[0] if alias else "*"
        require(len(alias) <= 1 and name not in found, "项目映射歧义")
        found[name] = (int(project), key)
    project, key = found.get(event["step"], found.get("*", (0, "")))
    require(project == event["project"] and key and UUID.fullmatch(event["key"]), "缺少原项目映射")
    reply = get(url, "/requests/by-key", {"Authorization": "Bearer " + key,
                "X-Expected-Project": str(project), "Idempotency-Key": event["key"]})
    require(UUID.fullmatch(reply["request"]) and reply["request"] == event.get("request", reply["request"]),
            "回执请求号不符")
    require(reply["outcome"] == "SUCCEEDED", "推理状态未确认")
    return dict(event, request=reply["request"], input=reply["input_tokens"],
                output=reply["output_tokens"], outcome=reply["outcome"], recovered=True)


def collect(events, base, credential):
    rows = []
    for event in events:
        project, request = event["project"], event.get("request", "")
        require(measured(project) and project > 0 and UUID.fullmatch(request), "缺少有效请求标识")
        result = get(base, f"/admin/v1/projects/{project}?view=USAGE&trace={request}",
                     {"Authorization": credential})
        item, = result["usage"]
        require(item["id"] == request, "项目查询未唯一命中")
        rows.append(item)
    return rows


def reconcile(events, usage, *, sandbox=False):
    """每笔只计一次，按 UTC、租户、任务和应用汇总。原始资料始终留在本地。"""
    ledger = {row["id"]: row for row in usage}
    require(events and len(ledger) == len(usage), "没有事件或账单重复")
    groups, seen, undelivered = {}, set(), 0
    for event in events:
        key, request = event["key"], event.get("request", "")
        require(UUID.fullmatch(key) and key not in seen, "重复或无效的操作号")
        seen.add(key)
        require(UUID.fullmatch(request) and request in ledger, "回执重复或缺失")
        row = ledger.pop(request)
        require(row["outcome"] == event["outcome"] == "SUCCEEDED", "推理未成功或用量待核")
        require(measured(event["project"]) and row["project"] == event["project"] and measured(row["project"]) and row["project"] > 0,
                "错配项目")
        require(measured(row["revision"]) and row["revision"] > 0
                and re.fullmatch("[a-zA-Z0-9._/-]{1,128}",row["model"])
                and measured(event.get("revision",row["revision"]))
                and event.get("revision", row["revision"]) == row["revision"]
                and event.get("model", row["model"]) == row["model"], "模型或版本错配")
        a, b = row["input_tokens"], row["output_tokens"]
        require(measured(a) and measured(b) and measured(event.get("input")) and measured(event.get("output"))
                and a == event["input"] and b == event["output"],
                "用量缺失或错配")
        cost = Decimal(str(row["estimated_usd"]))
        require(cost.is_finite() and cost >= 0, "金额未确认")
        require(measured(event["at"]), "时间缺失")
        date = datetime.fromtimestamp(event["at"] / 1000, timezone.utc).date().isoformat()
        require(re.fullmatch("[a-z0-9-]{1,64}", event["app"]) and re.fullmatch(
                "[a-zA-Z0-9._/-]{1,128}", event["step"]), "应用或阶段无效")
        for field in ("tenant", "user", "department", "run"):
            if field != "department" or field in event:
                require(re.fullmatch("[0-9a-f]{64}", event[field]) or
                        (field == "run" and UUID.fullmatch(event[field])), "无效归因")
        group = (date, event["tenant"], event.get("department"), event["user"], event["run"],
                 event["app"], event["step"], row["project"], row["revision"], row["model"])
        bucket = groups.setdefault(group, dict(calls=0, input=0, output=0, usd=Decimal(0)))
        bucket["calls"] += 1
        bucket["input"] += a
        bucket["output"] += b
        bucket["usd"] += cost
        undelivered += event.get("delivered") is not True
    require(not ledger, "存在未关联账单")
    fields = ("utc", "tenant", "department", "user", "run", "app", "step", "project", "revision", "model")
    rows = [dict(zip(fields, group), **values) for group, values in groups.items()]
    # 任务可跨 UTC 午夜和多个服务，跨租户或跨用户不能因 trace 相同而合并。
    tasks = {}
    for row in rows:
        identity = tuple(row[field] for field in fields[1:5])
        task = tasks.setdefault(identity, dict(zip(fields[1:5], identity), calls=0, input=0,
                                               output=0, usd=Decimal(0), apps=[]))
        for field in ("calls", "input", "output", "usd"):
            task[field] += row[field]
        if row["app"] not in task["apps"]:
            task["apps"].append(row["app"])
    return dict(decision="SANDBOX" if sandbox else "HOLD" if undelivered else "REVIEW",
                calls=len(events), undelivered=undelivered, usd=str(sum(r["usd"] for r in rows)),
                tasks=[dict(t, usd=str(t["usd"])) for t in tasks.values()],
                groups=[dict(r, usd=str(r["usd"])) for r in rows])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("events", type=Path)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--usage", type=Path, help="限定本次范围的网关 usage 导出")
    sources.add_argument("--control", help="控制面根地址，只读认证头从 NEXUS_USAGE_AUTH 环境变量取得")
    parser.add_argument("--recover", type=Path, help="受限 JSON 文件，按应用给出 url 和 bindings 文件路径")
    args = parser.parse_args()
    try:
        events = read_events(args.events)
        if args.recover:
            mapping = json.loads(args.recover.read_text())
            for index, event in enumerate(events):
                if event["outcome"] in ("UNCONFIRMED", "UNKNOWN") or not event.get("request"):
                    cfg = mapping[event["app"]]
                    events[index] = recover(event, cfg["url"], Path(cfg["bindings"]))
        usage = (json.loads(args.usage.read_text(), parse_float=Decimal)["usage"] if args.usage
                 else collect(events, args.control, os.environ["NEXUS_USAGE_AUTH"]))
        report = reconcile(events, usage)
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError, http.client.HTTPException):
        report = dict(decision="HOLD", reason="证据缺失、错配或只读查询失败")
    print(json.dumps(report, ensure_ascii=False))
    return int(report["decision"] == "HOLD")


if __name__ == "__main__":
    raise SystemExit(main())
