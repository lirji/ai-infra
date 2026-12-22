"""仅从已逐笔核销的回执生成有限、匿名的成本分布和耗时样本。"""
from collections import defaultdict
from decimal import Decimal
import hashlib
import math
from business_ledger import require


def contract(folder):
    digest=hashlib.sha256()
    for name in ("portfolio.py","stack_mock.py","stack_cases.py","index_cases.py","local_rank.py","index_proxy.py"):
        digest.update(hashlib.sha256((folder/name).read_bytes()).digest())
    return digest.hexdigest()


def operations(events,ledger):
    receipts={r["id"]:r for r in ledger}
    tasks=defaultdict(list)
    apps={}
    times=defaultdict(list)
    for item in events:
        row=receipts[item["request"]]
        duration=row["duration"]
        require(type(duration) is int and duration>=0,"网关耗时异常")
        app=item["app"]
        identity=tuple(item.get(k) for k in ("tenant","department","user","run"))
        tasks[identity].append(dict(app=app,step=item["step"],start=item["at"],ms=duration,
                                    tokens=item["input"]+item["output"],usd=str(row["estimated_usd"])))
        data=apps.setdefault(app,dict(app=app,calls=0,tokens=0,usd=Decimal(0)))
        data["calls"]+=1
        data["tokens"]+=item["input"]+item["output"]
        data["usd"]+=row["estimated_usd"]
        times[app].append(duration)
    for app,data in apps.items():
        data["usd"]=str(data["usd"])
        data["p95Ms"]=sorted(times[app])[math.ceil(.95*data["calls"])-1]
    # 每个应用保留最长的一次任务。时间从应用发起时算起，条长为网关计时，允许并行。
    slow={}
    for spans in tasks.values():
        spans.sort(key=lambda s:s["start"])
        offset=spans[0]["start"]
        for span in spans:
            span["start"]-=offset
        total=max(s["start"]+s["ms"] for s in spans)
        app=spans[0]["app"]
        if app not in slow or slow[app]["ms"]<total:
            slow[app]=dict(app=app,ms=total,spans=spans[:32],calls=len(spans))
    amount=sum(Decimal(a["usd"]) for a in apps.values())
    return dict(apps=sorted(apps.values(),key=lambda a:-Decimal(a["usd"])),traces=list(slow.values()),
                usd=str(amount),usdPerTask=str(round(amount/len(tasks),8)))
