"""受限四臂执行器。只运行本地确定性抽取和逐项证据核对，金标使用独立计分通道。"""
from copy import deepcopy
from claim_trial import check_claims,facts,trial
from v9_evaluation import array,digest,fields,integer,require,token


def extract(payload,keys):
    """首轮使用按登记次序遇到的首条事实，修正仅采纳有唯一反证的字段。"""
    evidence=payload["evidence"]
    if "previous" not in payload:
        return {key:next(doc[key] for doc in evidence.values() if key in doc) for key in keys}
    revised=payload["previous"].copy()
    for key,check in payload["checks"].items():
        if check["verdict"]=="CONTRADICTED":
            values={evidence[ref][key] for ref in check["refs"]}
            if len(values)==1:
                revised[key]=values.pop()
    return revised


def verify(payload,trusted):
    """验证器仅访问本题相同证据包内的获准依据，冲突时保留争议。"""
    output={}
    for key,value in payload["claims"].items():
        refs=[ref for ref in trusted if key in payload["evidence"][ref]]
        values={payload["evidence"][ref][key] for ref in refs}
        verdict="INSUFFICIENT" if len(values)!=1 else "SUPPORTED" if value in values else "CONTRADICTED"
        output[key]=dict(verdict=verdict,refs=refs)
    return output


def execute(data,current,clock):
    grant=deepcopy(current())
    pin=digest(grant)
    plan=grant["verificationPlan"]
    fields(data,"planDigest inputs")
    require(data["planDigest"]==digest(plan))
    require(plan["generator"]=="local-extract/1" and plan["verifier"]=="local-source/1")
    # 先复制并冻结输入，防止校验到派发之间变换字段或引用顺序。
    data=deepcopy(data)
    cases=plan["cases"]
    require(type(cases) is dict and 0<len(cases)<=5000 and cases.keys()==data["inputs"].keys())
    g,v,r=(integer(plan[k+"Nano"]) for k in ("generator","verifier","retrieval"))
    reserve=5*g+3*v+4*r
    require(reserve<=integer(plan["caseBudgetNano"]) and reserve*len(cases)<=integer(plan["totalBudgetNano"]))
    deadline=integer(plan["deadlineMs"],1)
    start=integer(plan["retrievalMs"],0,deadline-1)
    def live():
        if digest(current())!=pin or clock()>=integer(grant["expires"]):
            raise PermissionError()

    # 先检查整个批次的权限、请求字段和规则，禁止先跑便宜的臂或只提交有利结果。
    template=None
    prepared={}
    for key,case in cases.items():
        spec=data["inputs"][key]
        fields(spec,"order trusted fields")
        require(case["risk"]=="LOW" and token(case["question"]) and token(case["initial"]))
        for name,target in (("order",case["evidence"]),("fields",case["gold"])):
            refs=array(spec[name],64)
            require(len(refs)==len(set(refs)) and set(refs)==target.keys())
        # 同一试验使用固定模板，不能借逐题字段列表或排序传递金标。
        if template is None:
            template=tuple(token(k) for k in spec["fields"])
        require(tuple(spec["fields"])==template)
        trusted=array(spec["trusted"],64)
        require(len(trusted)==len(set(trusted)) and set(trusted)<=case["evidence"].keys())
        require(facts(case["rules"]).keys()<=facts(case["gold"]).keys())
        require(case["gold"].keys()<=set().union(*(facts(doc).keys() for doc in case["evidence"].values())))
        prepared[key]=dict(question=case["question"],initial=case["initial"],
                           evidence={ref:case["evidence"][ref] for ref in spec["order"]})
    rows={}
    for key,case in cases.items():
        spec=data["inputs"][key]
        base=prepared[key]
        rows[key]={}
        for arm in "ABCD":
            elapsed=start
            calls=rows[key][arm]=[]
            payload=base
            for i in range({"A":1,"B":1,"C":2,"D":4}[arm]):
                live()
                model=plan["verifier" if i%2 else "generator"]
                if i%2:
                    output=verify(deepcopy(payload),spec["trusted"])
                else:
                    output=extract(deepcopy(payload),template)
                # 合成时钟每步一毫秒，费用按登记上限模拟，禁止解释成实际模型时延或账单。
                elapsed+=1
                calls.append(dict(request=digest([pin,key,arm,i]),model=model,inputDigest=digest(payload),
                                  output=output,state="DONE",ms=1,nano=v if i%2 else g,writes=0))
                if i%2:
                    supported=check_claims(answer,output,base["evidence"])
                    conflict=any(answer[k]!=value for k,value in case["rules"].items())
                    if supported and not conflict:
                        break
                    payload=dict(base,previous=answer,checks=output,ruleConflict=conflict)
                else:
                    answer=output
                    payload=dict(base,claims=answer)
                if elapsed>=deadline:
                    break
    report=trial(dict(planDigest=digest(plan),rows=rows),plan)
    live()
    return dict(report,decision="HOLD",mode="LOCAL_SYNTHETIC",writes=0,receipts=digest(rows))
