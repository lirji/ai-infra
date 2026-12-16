"""按原始采样复盘双控制面长测。单节点退化、入口失败、证据不足分别列出。"""
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path


def summarize(rows, now, interval=30):
    counts = Counter()
    first = last = None
    gaps = 0
    for row in rows:
        stamp = datetime.fromisoformat(row["time"]).timestamp()
        if first is None:
            first = stamp
        elif not 0 < stamp-last <= interval*1.5:
            gaps += 1
        last = stamp
        counts["samples"] += 1
        if row.get("ok") is not True:
            counts["degraded"] += 1
        ready = row.get("ready")
        if ready == 1:
            counts["single_gateway"] += 1
        elif ready != 2:
            counts["entry_failed_or_unknown"] += 1
        controls = row.get("controls", {})
        if len(controls)!=2 or any(c.get("up")!=1 for c in controls.values()):
            counts["control_missing"] += 1
        # 早期采样把抓取缺失也写成 pool_timeout，必须以原始计数器为准。
        if any(c.get("hikaricp_connections_timeout_total",0)>0 for c in controls.values()):
            counts["pool_timeout_observed"] += 1
    if first is None:
        raise ValueError("没有采样")
    end = first + 86400
    if min(now,end)-last > interval*1.5:
        gaps += 1
    completed = now >= end and last >= end-interval*1.5
    return dict(counts=counts, gaps=gaps, hours=round((last-first)/3600,3),
                passed=bool(completed and not gaps and not counts["degraded"] and
                            not counts["entry_failed_or_unknown"] and not counts["single_gateway"]
                            and not counts["control_missing"] and not counts["pool_timeout_observed"]),
                completed=completed)


if __name__ == "__main__":
    with Path(".local/control-ha-soak.jsonl").open() as history:
        report=summarize(map(json.loads,history),datetime.now().timestamp())
    print(json.dumps(report,ensure_ascii=False))
    sys.exit(0 if report["passed"] else 1 if report["completed"] else 2)
