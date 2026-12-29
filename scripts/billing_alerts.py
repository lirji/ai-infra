"""从原生定时任务的完整快照提取已结束 UTC 日异常，不叠加周月或备用副本。"""
import json
from datetime import date,datetime,timezone
from pathlib import Path


def summarize(report, today):
    totals=dict(groups=0,differences=0,missing_invoice=0,unresolved=0)
    for row in report["periods"]:
        if row["span"]!="day" or date.fromisoformat(row["period"])>=today:
            continue
        for key in totals:
            count=row["exceptions" if key=="groups" else key]
            if type(count) is not int or count<0:
                raise ValueError("无效对账计数")
            totals[key]+=count
    return dict(status="review" if any(totals.values()) else "ok",**totals)


def current(path=Path(".local/billing.json"), *, metadata=False):
    """同步周期一分钟。超过三轮或报告异常时不得将未验证账目展示为正常。"""
    now=datetime.now(timezone.utc)
    with path.open("rb") as source:
        import os
        info=os.fstat(source.fileno())
        age=now.timestamp()-info.st_mtime
        timing=dict(sampledAt=int(info.st_mtime),ageSeconds=int(age)) if metadata else {}
        if not 0<=age<=180:
            return dict(status="stale",**timing)
        if info.st_size>32*1024*1024:
            return dict(status="oversize",**timing)
        return dict(summarize(json.load(source),now.date()),**timing)
