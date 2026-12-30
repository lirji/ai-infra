"""只读历史或重放两套冻结退款规则。没有网络、支付或真实工具调用入口。"""
from copy import deepcopy
from random import Random
from refund_policy import compare,evaluate,impact_index
from v9_evaluation import array,digest,fields,integer,require,token

SIDES=("base","candidate")


def replay(data,grant,current,clock):
    """非目标条件共用一份订单。每次补检、每侧执行和回执输出前重验授权。"""
    fields(data,"registries inputs")
    plan=grant["impactPlan"]
    policy=grant["replay"]
    fields(policy,"isolation origin view seed maxCases maxSearches expires")
    require(plan["schema"]=="impact-plan/2" and plan["changes"]==["policy"])
    mode=plan["mode"]
    require(policy["origin"]=={"TRACE":"HISTORY","SANDBOX":"SYNTHETIC","PAIRED":"REDACTED"}[mode])
    require(integer(policy["isolation"],1)!=integer(grant["project"],1))
    view=token(policy["view"])
    budget=integer(policy["maxSearches"],0,40000)
    keys=sorted(plan["cases"])
    require(0<len(keys)<=integer(policy["maxCases"],1,10000))
    require(set(keys)==data["inputs"].keys())
    require(plan["complete"] is True and not impact_index(plan,plan["index"])["reasons"])
    if mode=="TRACE":
        require(data["registries"] is None and budget==0)
    else:
        fields(data["registries"],"base candidate")
        require(budget>=4*len(keys))
        for side in SIDES:
            registry=array(data["registries"][side],1000)
            ref=dict(kind="policy",ref="returns",version=digest(registry))
            require(digest(ref)==plan[side]["policy"])
    frozen=digest(grant)
    deadline=min(integer(grant["expires"]),integer(policy["expires"]))
    def check():
        if digest(current())!=frozen or clock()>=deadline:
            raise PermissionError()
        return view

    results={}
    receipts={}
    searches=0
    rng=Random(integer(policy["seed"],0,2**32-1))
    rng.shuffle(keys)
    first=rng.randrange(2)
    for i,key in enumerate(keys):
        token(key)
        row=data["inputs"][key]
        pair=results[key]={}
        proof=receipts[key]=dict(writes=0)
        if mode!="TRACE":
            fields(row,"order rounds")
            fields(row["rounds"],"base candidate")
            require(row["order"]["view"]==view)
        else:
            fields(row,"base candidate")
        for side in (SIDES if (first+i)%2==0 else SIDES[::-1]):
            check()
            if mode=="TRACE":
                # 不用另一侧补缺失历史，也不在历史模式重新生成答案。
                observed=row[side]
                if observed is None:
                    return dict(decision="HOLD",reason="MISSING_HISTORY")
                fields(observed,"assets outcome writes")
                token(observed["outcome"])
                require(integer(observed["writes"])==0)
                receipt=digest([grant["inputDigest"],key,side,observed])
            else:
                rounds=iter(array(row["rounds"][side],2,0))
                def search(*_):
                    nonlocal searches
                    check()
                    searches+=1
                    require(searches<=budget)
                    return deepcopy(next(rounds,[]))
                result=evaluate(deepcopy(row["order"]),data["registries"][side],search,check,
                                lambda:int((deadline-clock())*1000))
                check()
                if result["reason"] in ("INVALID_EVIDENCE","TIMEOUT","BUDGET","SOURCE_INCOMPLETE"):
                    return dict(decision="HOLD",reason="INCOMPLETE")
                observed=dict(assets=digest(plan[side]),outcome=result.get("answer",result["action"]),writes=0)
                receipt=digest([grant["inputDigest"],key,side,observed,result])
            pair[side]=observed
            proof[side]=receipt
    report=compare(plan,dict(plan=digest(plan),results=results))
    check()
    for key,verdict in report["verdicts"].items():
        receipts[key]["verdict"]=verdict
    return dict(decision=report["decision"],mode=mode,cases=receipts,searches=searches,
                evaluation=digest(report),plan=digest(plan),writes=0)
