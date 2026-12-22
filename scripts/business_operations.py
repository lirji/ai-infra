"""仅从已逐笔核销的回执生成有限、匿名的成本分布和耗时样本。"""
from collections import defaultdict
from decimal import Decimal
import hashlib
import math
from business_ledger import require


def contract(folder):
    digest=hashlib.sha256()
    for name in ("linked.json","portfolio.py","stack_mock.py","stack_cases.py","index_cases.py","local_rank.py","index_proxy.py"):
        digest.update(hashlib.sha256((folder/name).read_bytes()).digest())
    return digest.hexdigest()


def operations(events,ledger,tools=()):
    receipts={r["id"]:r for r in ledger}
    tasks=defaultdict(list)
    apps={}
    dimensions={name:defaultdict(Decimal) for name in ("tenant","department","user","step")}
    times=defaultdict(list)
    for item in events:
        row=receipts[item["request"]]
        duration=row["duration"]
        require(type(duration) is int and duration>=0,"网关耗时异常")
        app=item["app"]
        identity=tuple(item.get(k) for k in ("tenant","department","user","run"))
        for name,groups in dimensions.items():
            if item.get(name):
                scope=() if name in ("tenant","step") else (item.get("tenant"),)
                groups[(*scope,item[name])]+=row["estimated_usd"]
        queue,first=row.get("queue_ms"),row.get("first")
        require(all(v is None or type(v) is int and v>=0 for v in (queue,first)),"网关分段耗时异常")
        tasks[identity].append(dict(app=app,step=item["step"],start=item["at"],ms=duration,
                                    queueMs=queue,firstMs=first,
                                    tokens=item["input"]+item["output"],usd=str(row["estimated_usd"])))
        data=apps.setdefault(app,dict(app=app,calls=0,tokens=0,usd=Decimal(0)))
        data["calls"]+=1
        data["tokens"]+=item["input"]+item["output"]
        data["usd"]+=row["estimated_usd"]
        times[app].append(duration)
    for app,data in apps.items():
        data["usd"]=str(data["usd"])
        data["p95Ms"]=sorted(times[app])[math.ceil(.95*data["calls"])-1]
    # 关联必须命中同一租户、部门、用户、任务的模型回执，工具不重复计费。
    for tool in tools:
        key=tuple(tool.get(k) for k in ("tenant","department","user","run"))
        duration=tool["durationUs"]
        store=tool.get("storeUs")
        require(key in tasks and tasks[key][0]["app"]=="agentscope" and tool["tool"]=="order_query"
                and tool["status"] in (200,404) and type(duration) is int and type(tool["at"]) is int
                and type(store) is int and 0<=store<=duration,"工具上下文或数据库耗时无效")
        tasks[key].append(dict(app="agentscope",step="order_query",start=tool["at"],
                              ms=duration/1000,storeMs=store/1000,status=tool["status"],tokens=0,usd="0"))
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
    # 仅返回维度内分布，避免通过长期稳定标识关联用户。
    spread={name:dict(count=len(groups),total=str(sum(groups.values(),Decimal(0))),
                      peak=str(max(groups.values(),default=Decimal(0)))) for name,groups in dimensions.items()}
    return dict(toolCalls=len(tools),distribution=spread,apps=sorted(apps.values(),key=lambda a:-Decimal(a["usd"])),traces=list(slow.values()),
                usd=str(amount),usdPerTask=str(round(amount/len(tasks),8)))


def artifacts(home):
    """按实际快照计算，排除环境、映射、密钥、缓存与评测记录。"""
    jars=sorted(home.glob("*.jar"))
    source=sorted((home/"src").rglob("*.py"))
    require(len(jars)==7 and source and (home/"gateway").is_file(),"应用快照缺失")
    aggregate=hashlib.sha256()
    for path in [home/"gateway",*jars,*source]:
        require(not path.is_symlink() and path.is_file(),"非法快照路径")
        with path.open("rb") as stream:
            key=hashlib.sha256()
            for piece in iter(lambda:stream.read(1048576),b""):
                key.update(piece)
        aggregate.update(path.relative_to(home).as_posix().encode()+b"\0"+key.digest())
    return aggregate.hexdigest()
