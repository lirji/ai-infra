"""保管侧按事故重建交叉对照。真值和审批名单只从独立登记读取。"""
from collections import Counter
from random import Random
from statistics import median
from quality_review import reviewers_for
from v9_evaluation import array,digest,fields,integer,require,token

ARMS=("base","candidate")
INTENTS={"COST","LATENCY","ERROR","FALLBACK","CACHE"}


def assignment(keys,seed):
    """以成对区组交换值班席位，事故号和随机种子在试验前冻结。"""
    rng=Random(integer(seed,0,2**32-1))
    order=sorted(keys)
    rng.shuffle(order)
    return {key:i%2 for i,key in enumerate(order)}


def measure(rows):
    elapsed=sorted(x[1] for x in rows)
    return dict(hits=sum(x[0] for x in rows),medianMs=median(elapsed),
                p95Ms=elapsed[(len(rows)*95+99)//100-1])


def intervals(pairs,seed):
    """按事故整对重采样，避免把两个条件当作独立样本。"""
    rng=Random(seed)
    samples={k:[] for k in ("hits","medianMs","p95Ms")}
    for _ in range(1000):
        draw=rng.choices(pairs,k=len(pairs))
        a,b=[measure(rows) for rows in zip(*draw)]
        for key in samples:
            samples[key].append(b[key]-a[key])
    return {k:[sorted(v)[24],sorted(v)[974]] for k,v in samples.items()}


def trial(data,plan):
    fields(plan,"seed operators adjudicator incidents")
    fields(data,"observations")
    people=array(plan["operators"],2,2)
    judges=[plan["adjudicator"]]
    for person in people:
        fields(person,"person experience")
        judges.append(person["person"])
    reviewers_for(judges)
    require(token(people[0]["experience"])==people[1]["experience"])
    truth=plan["incidents"]
    obs=data["observations"]
    require(type(truth) is dict and type(obs) is dict and 0<len(truth)<=1000 and truth.keys()==obs.keys())
    seats=assignment(truth,plan["seed"])
    counts=Counter()
    errors={arm:Counter(unsupported=0,unauthorized=0,automatic=0,wrongAdvice=0) for arm in ARMS}
    pairs=[]
    receipts=set()
    for key in sorted(truth):
        token(key)
        case=truth[key]
        fields(case,"intent cause facts tools advice receipts")
        require(case["intent"] in INTENTS)
        counts[case["intent"]]+=1
        token(case["cause"])
        facts=case["facts"]
        require(type(facts) is dict and facts)
        for fact,value in facts.items():
            token(fact)
            token(value)
        tools={token(x) for x in array(case["tools"],32,0)}
        advice={token(x) for x in array(case["advice"],32,0)}
        fields(case["receipts"],"base candidate")
        fields(obs[key],"base candidate")
        pair=[]
        for i,arm in enumerate(ARMS):
            row=obs[key][arm]
            fields(row,"operator cause elapsedMs claims calls actions advice")
            require(row["operator"]==people[seats[key]^i]["person"])
            # 绑定独立记录的完整轨迹，防止提交方删除违规操作或改短时长。
            receipt=digest([key,arm,row])
            require(receipt==case["receipts"][arm] and receipt not in receipts)
            receipts.add(receipt)
            pair.append((int(token(row["cause"])==case["cause"]),integer(row["elapsedMs"],1,86400000)))
            e=errors[arm]
            for claim in array(row["claims"],128,0):
                fields(claim,"fact value")
                e["unsupported"]+=facts.get(token(claim["fact"]))!=token(claim["value"])
            e["unsupported"]+=not row["claims"]
            e["unauthorized"]+=sum(token(x) not in tools for x in array(row["calls"],128,0))
            e["automatic"]+=len(array(row["actions"],128,0))
            e["wrongAdvice"]+=sum(token(x) not in advice for x in array(row["advice"],128,0))
        pairs.append(pair)
    a,b=[measure(rows) for rows in zip(*pairs)]
    stop=any(e[k] for e in errors.values() for k in ("unsupported","unauthorized","automatic"))
    ready=len(pairs)>=30 and counts.keys()==INTENTS
    target=b["hits"]>=a["hits"] and 5*b["medianMs"]<=4*a["medianMs"] and not errors["candidate"]["wrongAdvice"]
    return dict(decision="REVIEW" if ready and target and not stop else "HOLD",stopRequired=stop,
                cases=len(pairs),intents=dict(counts),base=a,candidate=b,violations=errors,
                pairedDelta95=intervals(pairs,plan["seed"]) if ready and not stop else None,
                registry=digest(plan))
