"""只读复核两份冻结的 UTC 采集窗。只输出可从来源重建的事实，不执行处置。"""
from collections import Counter,defaultdict
from quality_review import cost_change
from v9_evaluation import array,digest,fields,integer,require,token

PHASES=("QUEUE","CONNECT","FIRST_TOKEN","BODY","TOOL")
SIDES=("base","current")


def authorize(grant):
    """读取源文件前核验固定模板和单独费用权限。"""
    plan=grant["diagnosis"]
    fields(plan,"intent app base current")
    require(grant["ops"] is True and plan["intent"] in ("COST","LATENCY"))
    token(plan["app"])
    if plan["intent"]=="COST":
        require(grant["billing"] is True)


def timeline(row):
    """跨度须归属同一根请求，父先于子。按活跃阶段集合切段，每微秒只计一次。"""
    fields(row,"request app at trace durationUs spans")
    trace=token(row["trace"])
    duration=integer(row["durationUs"],1)
    bounds={"ROOT":(0,duration)}
    events=defaultdict(Counter)
    events[0]
    events[duration]
    for span in array(row["spans"],512,0):
        fields(span,"request trace id parent phase startUs endUs")
        require(span["request"]==row["request"] and span["trace"]==trace)
        key=token(span["id"])
        parent=token(span["parent"])
        phase=token(span["phase"])
        require(key not in bounds and parent in bounds and phase in PHASES)
        low,high=bounds[parent]
        start=integer(span["startUs"],low,high)
        end=integer(span["endUs"],start+1,high)
        bounds[key]=(start,end)
        events[start][phase]+=1
        events[end][phase]-=1
    active=Counter()
    elapsed=Counter()
    last=0
    for at,changes in sorted(events.items()):
        if at>last:
            group="+".join(k for k in PHASES if active[k]) or "UNOBSERVED"
            elapsed[group]+=at-last
        active.update(changes)
        last=at
    require(sum(elapsed.values())==duration and not any(active.values()))
    return dict(requestRef=digest([row["request"],trace]),durationUs=duration,
                segmentsUs=dict(elapsed),unobservedUs=elapsed["UNOBSERVED"])


def diagnose(data,grant,current,now):
    authorize(grant)
    fields(data,"base current")
    plan=grant["diagnosis"]
    priced=plan["intent"]=="COST"
    frozen=digest(grant)
    def live():
        require(digest(current())==frozen)
        return True

    windows={}
    seen=set()
    missing=0
    for side in SIDES:
        live()
        spec=plan[side]
        fields(spec,"start end source expected snapshot")
        start=integer(spec["start"])
        end=integer(spec["end"],start+1,int(now))
        rows=array(data[side],100000,0)
        require(digest(rows)==spec["snapshot"])
        expected=integer(spec["expected"],len(rows),100000)
        gap=expected-len(rows)
        window=windows[side]=dict(start=start,end=end,source=token(spec["source"]),snapshot=spec["snapshot"],
                                  observed=len(rows),missingRows=gap)
        missing+=gap
        for row in rows:
            request=token(row["request"])
            require(request not in seen and row["app"]==plan["app"])
            seen.add(request)
            integer(row["at"],start,end-1)
        if priced:
            window["unpriced"]=sum(r["nano"] is None for r in rows)
        else:
            traces=sorted(map(timeline,rows),key=lambda x:(x["durationUs"],x["requestRef"]))
            window["incomplete"]=sum(t["unobservedUs"]>0 for t in traces)
            missing+=window["incomplete"]+int(not traces)
            # 最近秩 P95 和最慢请求各自返回原链路，避免跨样本拼接。
            for metric,i in (("p95",(95*len(rows)+99)//100-1),("slowest",-1)):
                fact=traces[i] if traces else None
                window[metric]=dict(fact,id=digest([spec,metric,fact])) if fact else None
    a,b=windows.values()
    require(a["end"]<=b["start"] and a["end"]-a["start"]==b["end"]-b["start"])
    result=dict(decision="REVIEW")
    if priced:
        def charges(rows):
            return [{k:v for k,v in row.items() if k!="at"} for row in rows]
        result=cost_change(charges(data["base"]),charges(data["current"]),live,priced=True)
        for fact in result["facts"]:
            fact["id"]=digest([plan,fact])
    if priced and (missing or result["missing"]):
        for fact in result["facts"]:
            fact["change"]="KNOWN_ONLY"
            fact["id"]=digest([plan,{k:v for k,v in fact.items() if k!="id"}])
    if missing:
        result["decision"]="HOLD"
    live()
    return dict(result,windows=windows,intent=plan["intent"],scope=digest(plan),unit="nano" if priced else "us")
