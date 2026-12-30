"""按题族重采样，校准与解盲使用互不相交的输入。只给出复核资格。"""
from collections import Counter,defaultdict
from random import Random
from v9_evaluation import fields,integer,require,token


def summarize(rows,weights):
    """同族跨层共用一个向量。每层保留题数、改善、退化和平方权重分母。"""
    groups=defaultdict(Counter)
    sizes=Counter()
    totals=Counter()
    for family,layer,change in rows:
        require(layer in weights and change in (-1,0,1))
        groups[family][layer]+=1
        groups[family][layer,1]+=change
        sizes[family]+=1
        totals[layer,change]+=1
    layers=sorted(weights)
    stats={}
    vectors=[]
    for layer in layers:
        counts=[g[layer] for g in groups.values() if g[layer]]
        n=sum(counts)
        stats[layer]=dict(cases=n,families=len(counts),improved=totals[layer,1],regressed=totals[layer,-1],
                          effective=n*n/sum(x*x for x in counts) if n else 0)
    for key in sorted(groups):
        g=groups[key]
        vectors.append(tuple((g[k],g[k,1]) for k in layers))
    n=len(rows)
    result=dict(cases=n,families=len(groups),effective=n*n/sum(x*x for x in sizes.values()) if n else 0,
                sizeHistogram=dict(sorted(Counter(sizes.values()).items())),strata=stats)
    if any(s["cases"]==0 for s in stats.values()):
        return result,None
    result["delta"]=sum(weights[k]*(s["improved"]-s["regressed"])/s["cases"] for k,s in stats.items())/10000
    return result,vectors


def draws(vectors,weights,count,seed,rounds):
    """族内保持原有配对和相关性，每轮重新归一化各层分母。"""
    rng=Random(seed)
    factors=[weights[k]/10000 for k in sorted(weights)]
    output=[]
    for _ in range(rounds):
        sampled=Counter(rng.choices(vectors,k=count))
        delta=0
        for i,w in enumerate(factors):
            n=d=0
            for v,mult in sampled.items():
                a,b=v[i]
                n+=a*mult
                d+=b*mult
            if not n:
                return None
            delta+=w*d/n
        output.append(delta)
    return sorted(output)


def infer(plan,calibration,blind):
    """以独立校准族的中心化误差模拟零改善与设计备择。目标同时满足点估计和区间门槛。"""
    fields(plan,"weights families minCases minEffective powerBps alternativeBps seed")
    weights=plan["weights"]
    require(type(weights) is dict and 1<=len(weights)<=8)
    require(sum(integer(w,1,10000) for w in weights.values())==10000)
    for name in weights:
        token(name)
    count=integer(plan["families"],30,10000)
    minimum=integer(plan["minCases"],count,10000)
    effective=integer(plan["minEffective"],30,count)
    power=integer(plan["powerBps"],8000,10000)/10000
    alternative=integer(plan["alternativeBps"],301,10000)/10000
    seed=integer(plan["seed"],0,2**32-1)
    require({r[0] for r in calibration}.isdisjoint(r[0] for r in blind))
    fit,pilot=summarize(calibration,weights)
    actual,groups=summarize(blind,weights)
    report=dict(calibration=fit,observed=actual,interval95=None,decision="HOLD")
    def stop(reason):
        return dict(report,reason=reason)
    if (not pilot or not groups or len(groups)!=count or actual["cases"]<minimum or actual["effective"]<effective
            or any(s["effective"]<30 for data in (fit,actual) for s in data["strata"].values())):
        return stop("SAMPLE_SHORT")
    # 可改善幅度不能超过校准集中实际发生分歧的比例。
    discord=sum(weights[k]*(s["improved"]+s["regressed"])/s["cases"] for k,s in fit["strata"].items())/10000
    if discord<alternative:
        return stop("ALTERNATIVE_UNSUPPORTED")
    # 用互不重叠的随机序列估计临界值与模拟通过率，避免在同一批样本反推误判率。
    reference=draws(pilot,weights,count,seed,5000)
    trials=draws(pilot,weights,count,seed+1,5000)
    if not reference or not trials or reference[124]==reference[4874]:
        return stop("CALIBRATION_DEGENERATE")
    error=reference[124]-fit["delta"]
    def rate(effect):
        return sum(d-fit["delta"]+effect>=.03 and d-fit["delta"]+effect+error>0 for d in trials)/len(trials)
    simulation=dict(method="centered-family/1",rounds=len(trials),nullRate=rate(0),power=rate(alternative),
                    alternative=alternative,discordance=discord,seed=seed)
    report["simulation"]=simulation
    if simulation["power"]<power or simulation["nullRate"]>.05:
        return stop("CALIBRATION_FAILED")
    sample=draws(groups,weights,count,seed+2,2000)
    if not sample or sample[49]==sample[1949]:
        return stop("DEGENERATE_INTERVAL")
    report["interval95"]=[sample[49],sample[1949]]
    if actual["delta"]<.03 or sample[49]<=0:
        return stop("NO_GAIN")
    return dict(report,decision="REVIEW")
