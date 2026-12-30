"""核对同一到达序列的交替实验。电费只按完整采样区间计算，失败请求与空闲不扣除。"""
from decimal import Decimal
from fractions import Fraction
from math import ceil

from inference_review import engine, ratio
from v9_evaluation import array,digest,fields,integer,require,token

HOUR_US=3600000000
KWH_MW_US=HOUR_US*1000000


FACTORS = ("batch","cache","precision","draft","split","replicas")


def validate_devices(plan):
    require(type(plan["devices"]) is dict and 0<len(plan["devices"])<=128)
    for uid,device in plan["devices"].items():
        fields(device,"model driver firmware capacityMiB")
        token(uid)
        for k in ("model","driver","firmware"):
            token(device[k])
        integer(device["capacityMiB"],1)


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
    validate_devices(plan)
    factor=plan["factor"]
    require(factor in FACTORS)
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
        quiet=quiet+1 if load<=low and not queue and not unknown and free>=required else 0
    if now-previous>=period:
        return result("FREEZE")
    if now<integer(plan["cooldownUntil"]):
        return result("COOLDOWN")
    if high>=3 and current<maximum:
        return result("ADD_ONE",current+1)
    if quiet>=10 and current>max(reserve,minimum):
        return result("DRAIN" if inflight else "RECHECK_BEFORE_REMOVE",current if inflight else current-1)
    return result("KEEP")


def fallback(data,plan,now):
    """冻结动态池后先核对所有在途终态，再按稳定配置的真实完成量核算回退容量。"""
    fields(plan,"active stable epoch devices inflight minGoodPerSecond maxMs periodSec approvals")
    fields(data,"events")
    require(token(plan["active"])!=token(plan["stable"]))
    epoch=integer(plan["epoch"],1)
    devices={token(x) for x in array(plan["devices"],512)}
    require(len(devices)==len(plan["devices"]))
    pending={token(k) for k in array(plan["inflight"],10000,0)}
    require(len(pending)==len(plan["inflight"]))
    period=integer(plan["periodSec"],1)
    minimum=integer(plan["minGoodPerSecond"],1)
    max_ms=integer(plan["maxMs"],1)
    stages=("STOP","DRAIN","STATIC","PROBE")
    last=0
    def stop(reason):
        return dict(decision="HOLD",reason=reason,applyAllowed=False)
    for i,row in enumerate(array(data["events"],4,4)):
        fields(row,"stage at epoch revision devices healthy settled admitted results")
        stage=stages[i]
        require(row["stage"]==stage and digest(row)==plan["approvals"][stage])
        at=integer(row["at"],last,now)
        if row["healthy"] is not True or integer(row["epoch"])!=epoch+int(i>=2):
            return stop("TELEMETRY_OR_EPOCH")
        if row["revision"]!=plan["stable" if i>=2 else "active"]:
            return stop("REVISION")
        if i>=2 and (set(array(row["devices"],512))!=devices or len(row["devices"])!=len(devices)):
            return stop("DEVICE_SET")
        if i<3 and (integer(row["admitted"]) or row["results"]!=[]):
            return stop("NOT_ISOLATED")
        if stage=="DRAIN":
            settled=array(row["settled"],10000,0)
            if set(settled)!=pending or len(settled)!=len(pending):
                return stop("PENDING")
        else:
            require(row["settled"]==[])
        if stage=="PROBE":
            if at-last!=period or now-at>=period:
                return stop("STALE")
            seen=set()
            good=0
            for sample in array(row["results"],100000,0):
                fields(sample,"id correct ms")
                key=token(sample["id"])
                require(key not in seen and key not in pending)
                seen.add(key)
                good+=int(integer(sample["ms"],1)<=max_ms and sample["correct"] is True)
            if len(seen)!=integer(row["admitted"]) or good<minimum*period:
                return stop("CAPACITY")
        last=at
    return dict(decision="REVIEW",good=good,seconds=period,epoch=epoch+1,applyAllowed=False)
