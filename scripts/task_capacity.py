"""对照滚动期连接上界及 C1–C8 实测摘要。所有轮次保留，不替代独立压力演练。"""
from v9_evaluation import array,digest,fields,integer,require,token

POOLS="online lookup import repair analysis".split()


def connections(plan):
    """每个池使用独立非特权登录，计入滚动扩出的所有副本及数据库角色实际连接上限。"""
    fields(plan,"maximum reserved replicas surge pools")
    maximum=integer(plan["maximum"],1)
    available=maximum-integer(plan["reserved"],1,maximum)
    copies=integer(plan["replicas"],1)+integer(plan["surge"])
    fields(plan["pools"]," ".join(POOLS))
    seen=set()
    total=0
    required={}
    for key,spec in plan["pools"].items():
        fields(spec,"login limit perReplica privileged")
        login=token(spec["login"])
        require(login not in seen and spec["privileged"] is False)
        seen.add(login)
        cap=integer(spec["limit"],1)
        required[key]=integer(spec["perReplica"],1)*copies
        require(required[key]<=cap)
        total+=cap
    return dict(available=available,limits=total,needed=required,headroom=available-total,
                decision="HOLD" if total>available else "REVIEW",applyAllowed=False)


def pct(values,rank):
    values=sorted(integer(v) for v in array(values,100000))
    return values[(len(values)*rank+99)//100-1]


def assess(key,r,plan):
    """各场景从实测分子分母、时刻和错误计数复算，不读取自报通过标志。"""
    if key=="C1":
        fields(r,"steady burst hot sent confirmed replayed isolated pending worstWaitMs recoveredSec")
        steady,burst=integer(r["steady"]),integer(r["burst"])
        sent=integer(r["sent"])
        counted=sum(integer(r[k]) for k in ("confirmed","replayed","isolated","pending"))
        ok=(steady>=348*3600 and burst>=1042*300 and steady+burst==sent==counted and
            integer(r["hot"],0,sent)*10>=6*sent and integer(r["worstWaitMs"])<=plan["waitMs"]
            and integer(r["recoveredSec"])<=900)
        return ok,dict(steady=steady/3600,burst=burst/300,difference=sent-counted)
    if key=="C2":
        fields(r,"rows bytes walBytes free total lagMs missingBlocked")
        size=integer(r["bytes"],1)
        per=size/integer(r["rows"],1)
        total=integer(r["total"],1)
        free=integer(r["free"],0,total)
        action="STOP" if free*100<15*total else "WARN" if free*100<30*total else "KEEP"
        return (action!="STOP" and r["missingBlocked"] is True and integer(r["lagMs"])<=plan["lagMs"],
                dict(bytesPerRow=per,walRatio=integer(r["walBytes"])/size,action=action))
    if key=="C3":
        fields(r,"ms maxBytes pageSize missing duplicates expiredDenied")
        p95,p99=pct(r["ms"],95),pct(r["ms"],99)
        return (p95<=500 and p99<=1500 and integer(r["maxBytes"],1)<=1048576 and integer(r["pageSize"])==50
                and integer(r["missing"])+integer(r["duplicates"])==0 and r["expiredDenied"] is True,
                dict(p95=p95,p99=p99))
    if key=="C4":
        fields(r,"baseline ingest rebuild timeouts incorrect rejects")
        a,b,c=[pct(r[k],95) for k in ("baseline","ingest","rebuild")]
        return (len(r["baseline"])==len(r["ingest"])==len(r["rebuild"]) and max(a,b,c)<=plan["onlineMs"]
                and max(b,c)*10<=a*11 and sum(integer(r[k]) for k in ("timeouts","incorrect","rejects"))==0,
                dict(baseline=a,ingest=b,rebuild=c))
    if key=="C5":
        fields(r,"backlogHours seconds arrivals confirmed initial repeated isolated stalledSec alertSec")
        seconds=integer(r["seconds"],1)
        arrivals=integer(r["arrivals"])
        remaining=integer(r["initial"],1)+arrivals-integer(r["confirmed"])
        return (integer(r["backlogHours"])>=24 and seconds<=7200 and arrivals>=300*seconds and remaining==0
                and integer(r["repeated"])*100>=arrivals and integer(r["isolated"])>0
                and integer(r["stalledSec"])>=300 and 300<=integer(r["alertSec"])<=360,
                dict(remaining=remaining,rate=arrivals/seconds))
    if key=="C6":
        fields(r,"source restored expectedRevision actualRevision missingDenied oldVisible")
        return (token(r["source"])==r["restored"] and integer(r["expectedRevision"])==integer(r["actualRevision"])
                and r["missingDenied"] is True and integer(r["oldVisible"])==0,dict(revision=r["actualRevision"]))
    if key=="C7":
        fields(r,"onlineMs lookupMs revokeMs worstWaitMs budget spent pending deadlocks saturated")
        headroom=integer(r["budget"])-integer(r["spent"])-integer(r["pending"])
        return (r["saturated"] is True and headroom>=0 and integer(r["deadlocks"])==0 and
                max(integer(r[k]) for k in ("onlineMs","lookupMs","revokeMs"))<=plan["onlineMs"]
                and integer(r["worstWaitMs"])<=plan["waitMs"],dict(headroom=headroom))
    fields(r,"gapAt detectedAt bootBefore bootAfter singleCapacity demand frozen")
    lag=integer(r["detectedAt"])-integer(r["gapAt"])
    return (0<=lag<=2*plan["periodSec"] and token(r["bootBefore"])!=token(r["bootAfter"])
            and integer(r["singleCapacity"])>=integer(r["demand"],1) and r["frozen"] is True,dict(detectionSec=lag))


def audit(data,plan):
    fields(plan,"environment waitMs lagMs onlineMs periodSec connections runs")
    require(plan["environment"] in ("ISOLATED","SYNTHETIC"))
    for key in ("waitMs","lagMs","onlineMs","periodSec"):
        integer(plan[key],1)
    budget=connections(plan["connections"])
    fields(data,"runs")
    require(data["runs"].keys()==plan["runs"].keys()=={f"C{i}" for i in range(1,9)})
    ids=set()
    report={}
    failed=[]
    for key,series in data["runs"].items():
        report[key]=[]
        require(len(plan["runs"][key])==len(series))
        for row,pin in zip(array(series,100,3),plan["runs"][key]):
            fields(row,"boot observations")
            require(token(row["boot"]) not in ids and digest(row)==pin)
            ids.add(row["boot"])
            ok,metrics=assess(key,row["observations"],plan)
            report[key].append(dict(metrics,passed=ok))
            if not ok:
                failed.append(row["boot"])
    ready=not failed and budget["decision"]=="REVIEW" and plan["environment"]=="ISOLATED"
    return dict(decision="REVIEW" if ready else "HOLD",connections=budget,failed=failed,scenarios=report,applyAllowed=False)
