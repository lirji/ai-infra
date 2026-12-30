"""核对同一到达序列的交替实验。电费只按完整采样区间计算，失败请求与空闲不扣除。"""
from decimal import Decimal
from fractions import Fraction
from math import ceil

from inference_review import engine, ratio
from v9_evaluation import array,digest,fields,integer,require,token

HOUR_US=3600000000
KWH_MW_US=HOUR_US*1000000


def energy(plan, trace, start, end):
    """按采样中点线性插值，截到整段请求窗。拒绝边界外推、设备替换及查询过慢。"""
    inventory=plan["devices"]
    prev=None
    area=Fraction(0)
    peak={}
    for i,point in enumerate(array(trace,100000,2)):
        fields(point,"atUs uncertaintyUs devices")
        at=integer(point["atUs"])
        integer(point["uncertaintyUs"],0,integer(plan["maxSkewUs"]))
        require(type(point["devices"]) is dict and point["devices"].keys()==inventory.keys())
        power=0
        for uid,card in point["devices"].items():
            fields(card,"model driver firmware capacityMiB powerMw usedMiB")
            require({k:card[k] for k in inventory[uid]}==inventory[uid])
            capacity=integer(card["capacityMiB"],1)
            peak[uid]=max(peak.get(uid,0),integer(card["usedMiB"],0,capacity))
            power+=integer(card["powerMw"],1)
        if i==0:
            require(at<=start)
        else:
            t,w=prev
            require(0<at-t<=integer(plan["maxGapUs"],1))
            left,right=max(t,start),min(at,end)
            if left<right:
                mean=w+Fraction((power-w)*(left+right-2*t),2*(at-t))
                area+=mean*(right-left)
        prev=at,power
    require(prev[0]>=end and area>0)
    kwh=area/KWH_MW_US
    charge=ceil(kwh*integer(plan["electricityNanoPerKwh"])+Fraction(
        (end-start)*integer(plan["fixedNanoPerHour"]),HOUR_US))
    return dict(kwh=ratio(kwh.numerator,kwh.denominator),peakMiB=peak,costNano=charge)


def compare(data,plan):
    fields(plan,"devices maxSkewUs maxGapUs electricityNanoPerKwh fixedNanoPerHour arrivals dataset "
                "firstLimitUs totalLimitUs tpotLimitUs intervalUs base candidate factor rounds")
    fields(data,"planDigest runs")
    require(data["planDigest"]==digest(plan))
    require(type(plan["devices"]) is dict and 0<len(plan["devices"])<=128)
    for uid,device in plan["devices"].items():
        fields(device,"model driver firmware capacityMiB")
        token(uid)
        for k in ("model","driver","firmware"):
            token(device[k])
        integer(device["capacityMiB"],1)
    factor=plan["factor"]
    require(factor in ("batch","cache","precision","draft","split","replicas"))
    for name in ("base","candidate"):
        config=plan[name]
        fields(config,"image parent tokenizer batch cache precision draft split replicas")
        for value in config.values():
            token(value)
    require([k for k,v in plan["base"].items() if plan["candidate"][k]!=v]==[factor])
    arrivals=array(plan["arrivals"],100000,100)
    interval=integer(plan["intervalUs"],1)
    last=0
    for row in arrivals:
        fields(row,"tenant atUs question pool")
        token(row["question"])
        token(row["tenant"])
        require(row["pool"] in ("INTERACTIVE","BATCH"))
        last=integer(row["atUs"],last,interval-1)
    rounds=integer(plan["rounds"],3,100)
    results=[]
    launches=set()
    end=0
    ok=True
    for i,row in enumerate(array(data["runs"],2*rounds,2*rounds)):
        fields(row,"launch startUs durationUs config points samples")
        key="candidate" if i%2 else "base"
        require(token(row["launch"]) not in launches and row["config"]==digest(plan[key]))
        launches.add(row["launch"])
        start=integer(row["startUs"],end)
        duration=integer(row["durationUs"],last+1,interval)
        end=start+duration
        meter=energy(plan,row["points"],start,end)
        samples=list(array(row["samples"],len(arrivals),len(arrivals)))
        pools={}
        for j,entry in enumerate(samples):
            fields(entry,"arrival result")
            a=arrivals[j]
            require(digest(entry["arrival"])==digest(a))
            s=entry["result"]
            samples[j]=s
            require(integer(s["ordinal"])==j and s["tenant"]==a["tenant"] and a["atUs"]+integer(s["totalUs"])<=duration)
            require(type(s["correct"]) is bool)
            pools.setdefault(a["pool"],[]).append(s)
        def measure(rows,cost):
            return engine(dict(schema="engine-samples/1",run=row["launch"],dataset=plan["dataset"],
                               config=row["config"],intervalUs=duration,costNano=cost,samples=rows,
                               **{k:plan[k] for k in ("firstLimitUs","totalLimitUs","tpotLimitUs")}))
        metrics=measure(samples,meter["costNano"])
        split={pool:measure(group,None) for pool,group in pools.items()}
        ok &= (metrics["measuredTpot"]>=100 and metrics["failed"]==0
               and metrics["worstTenantShare"]=="1" and meter["costNano"]>0)
        results.append(dict(arm=key,launch=row["launch"],durationUs=duration,meter=meter,metrics=metrics,
                            pools={p:{k:v[k] for k in ("samples","failed","goodPerSecond","worstTenantShare","latency")}
                                   for p,v in split.items()}))
    for before,after in zip(results[::2],results[1::2]):
        if not ok:
            break
        base,candidate=before["metrics"],after["metrics"]
        q,q2=(Decimal(x["goodPerSecond"]) for x in (base,candidate))
        cost,cost2=(Decimal(x["nanoPerMillion"]) for x in (base,candidate))
        ok &= q2>=q and cost2<=cost and (q2*10>=q*11 or cost2*10<=cost*9)
    return dict(decision="REVIEW" if ok else "HOLD",factor=factor,runs=results,
                p99Decision=False,scaleAllowed=False)


def capacity(data, plan, now):
    """只提建议，未决、遥测过期或压力未解除时绝不建议下线。"""
    fields(plan,"revision current minimum maximum reserve queueTarget lowBps periodSec cooldownUntil freeRequiredMiB")
    fields(data,"planDigest windows")
    require(data["planDigest"]==digest(plan))
    token(plan["revision"])
    minimum=integer(plan["minimum"],1)
    maximum=integer(plan["maximum"],minimum)
    current=integer(plan["current"],minimum,maximum)
    reserve=integer(plan["reserve"],1,current)
    target=integer(plan["queueTarget"])
    low=integer(plan["lowBps"],0,9999)
    period=integer(plan["periodSec"],1)
    required=integer(plan["freeRequiredMiB"],1)
    high=quiet=0
    previous=None
    def result(action, desired=current):
        return dict(decision="HOLD",action=action,desired=desired,revision=plan["revision"],applyAllowed=False)
    for w in array(data["windows"],10000):
        fields(w,"end revision queue loadBps unknown inflight freeMiB healthy")
        end=integer(w["end"],0,now)
        if w["revision"]!=plan["revision"] or w["healthy"] is not True:
            return result("FREEZE")
        if previous is not None and end-previous!=period:
            return result("FREEZE")
        previous=end
        queue=integer(w["queue"])
        load=integer(w["loadBps"],0,10000)
        unknown=integer(w["unknown"])
        free=integer(w["freeMiB"])
        inflight=integer(w["inflight"])
        high=high+1 if queue>target and free>=required else 0
        quiet=quiet+1 if load<=low and not queue and not unknown else 0
    if now-previous>=period:
        return result("FREEZE")
    if now<integer(plan["cooldownUntil"]):
        return result("COOLDOWN")
    if high>=3 and current<maximum:
        return result("ADD_ONE",current+1)
    if quiet>=10 and current>max(reserve,minimum):
        return result("DRAIN" if inflight else "RECHECK_BEFORE_REMOVE",current if inflight else current-1)
    return result("KEEP")
