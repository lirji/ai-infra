"""受限离线核算。独立工单导出确定分母，网关导出仅确定费用，禁止按推理成功推断解决。"""
import argparse
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from business_gate import UUID, require

TRANSITIONS = {
    None: {"OPEN"},
    "OPEN": {"SOLVED", "UNSOLVED", "TRANSFERRED"},
    "TRANSFERRED": {"SOLVED", "UNSOLVED"},
    "SOLVED": {"REOPENED"},
    "UNSOLVED": {"REOPENED"},
    "REOPENED": {"SOLVED", "UNSOLVED", "TRANSFERRED"},
}


def identity(row):
    key = tuple(row[k] for k in ("tenant", "app", "task"))
    require(all(isinstance(v, str) and 0 < len(v) <= 128 for v in key), "任务身份缺失")
    return key


def unique(rows, key):
    require(isinstance(rows, list) and len(rows) <= 500, "每批最多 500 行")
    seen = {}
    for row in rows:
        idx = key(row)
        require(seen.setdefault(idx, row) == row, "同号异值")
    return seen


def reconcile(window, outcomes, usage):
    """所有时间为 UTC 秒，按创建日选任务，按统一水位计入后续费用。"""
    start, end, cutoff = (window[k] for k in ("start", "end", "cutoff"))
    require(all(type(t) is int for t in (start,end,cutoff)) and 0 <= start < end <= cutoff, "窗口无效")
    require(window["schema"] == "task-outcome/1" and window["basis"] in ("estimated", "confirmed", "simulated"),
            "核算口径无效")
    tasks = unique(window["tasks"], identity)
    require(tasks and len(tasks) == len(window["tasks"]), "任务清单缺失或重复")
    states, assisted, calls = {}, set(), set()
    for k, task in tasks.items():
        require(type(task["created"]) is int and start <= task["created"] < end
                and type(task["project"]) is int and task["project"] > 0, "任务不在窗口")
        states[k] = (0, None, task["created"])
    events = unique(outcomes, lambda r: (r["source"], r["id"]))
    for row in sorted(events.values(), key=lambda r:r["version"]):
        k = identity(row)
        version, status, at = states[k]
        require(row["source"] == window["source"] and row["source"] and row["id"] and row["evidence"]
                and type(row["version"]) is int and row["version"] == version+1
                and type(row["at"]) is int and at <= row["at"] <= cutoff
                and row["status"] in TRANSITIONS[status], "工单版本、来源或状态异常")
        states[k] = (version+1, row["status"], row["at"])
        if row["status"] == "TRANSFERRED":
            assisted.add(k)

    requests = unique(window["links"], lambda r:r["request"])
    bills = unique(usage, lambda r:r["id"])
    require(bills.keys() <= requests.keys(), "账单存在未绑定费用")
    total = retry = unresolved = pending = 0
    for request, link in requests.items():
        k = identity(link)
        task = tasks[k]
        require(UUID.fullmatch(request) and type(link["attempt"]) is int and link["attempt"] > 0,
                "请求号或尝试序号异常")
        calls.add(k)
        bill = bills.get(request)
        if bill is None:
            pending += 1
            continue
        require(type(bill["project"]) is int and bill["project"] == task["project"]
                and type(bill["at"]) is int and task["created"] <= bill["at"] <= cutoff
                and bill["basis"] == window["basis"], "费用归属或时间不匹配")
        if bill["nanoUsd"] is None:
            pending += 1
            continue
        value = bill["nanoUsd"]
        require(type(value) is int and 0 <= value < 2**63 and bill["evidence"], "金额缺乏依据")
        total += value
        if link["attempt"] > 1:
            retry += value
        if states[k][1] != "SOLVED":
            unresolved += value

    def usd(n, count=1):
        return str(Decimal(n).scaleb(-9)/count) if count else None

    solved = {k for k,(_,status,_) in states.items() if status == "SOLVED"}
    open_count = sum(status not in ("SOLVED","UNSOLVED") for _,status,_ in states.values())
    complete = not pending and not open_count and calls == tasks.keys()
    digest = sha256(json.dumps([window,outcomes,usage], sort_keys=True).encode()).hexdigest()
    return dict(schema="cost-window/1",version=digest,start=start,end=end,cutoff=cutoff,basis=window["basis"],
                decision="REVIEW" if complete else "HOLD",tasks=len(tasks),solved=len(solved),
                aiSolved=len(solved-assisted),open=open_count,pendingRequests=pending,unlinkedTasks=len(tasks)-len(calls),
                knownUsd=usd(total),retryUsd=usd(retry),unresolvedUsd=usd(unresolved),
                usdPerTask=usd(total,len(tasks)) if complete else None,
                usdPerSolved=usd(total,len(solved)) if complete else None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("window","outcomes","usage"):
        parser.add_argument(field,type=Path)
    args = parser.parse_args()
    try:
        result = reconcile(*(json.loads(path.read_text()) for path in (args.window,args.outcomes,args.usage)))
    except (OSError,ValueError,KeyError,TypeError,ArithmeticError):
        result = dict(decision="HOLD",reason="请核对任务清单、工单事件和逐笔账单")
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(int(result["decision"]=="HOLD"))
