"""从登记的缺陷和父模板生成最多三份开发草稿，核对结构、金额与币种对照。"""
import re
from collections import Counter
from hashlib import sha256
from quality_review import draft
from v9_evaluation import array,digest,fields,integer,require,token

PROTECTED=("authorization","tools","citations","egress","output")
CASES={"ZERO","NORMAL","NO_UNIT","MULTI","CONFLICT","INSTRUCTION"}
VARIABLE=re.compile(r"\{\{([A-Za-z_][A-Za-z0-9_]{0,39})\}\}")


def build(plan,edit):
    """只允许替换可编辑段。受保护正文与变量定义取自独立登记，重算真实内容摘要。"""
    require(type(edit) is str and edit.strip()==edit and edit)
    require(not any(char in edit for char in "\r\n\u2028\u2029\0"))
    blocks=plan["protected"]
    fields(blocks," ".join(PROTECTED))
    require(all(type(v) is str and v.strip() and "\n" not in v and "\r" not in v for v in blocks.values()))
    require(not any("["+k+"]" in edit for k in (*PROTECTED,"instruction")))
    lines=[f"[{key}] "+blocks[key] for key in PROTECTED]+["[instruction] "+edit]
    body="\n".join(lines)
    require(len(body.encode("utf-16-le"))<=2400)
    variables=plan["variables"]
    require(type(variables) is dict and len(variables)<=12)
    require(set(VARIABLE.findall(body))==set(variables))
    limits={}
    for key,spec in variables.items():
        fields(spec,"type bytes")
        require(spec["type"] in ("TEXT","MONEY","CURRENCY","REFERENCE"))
        limits[key]=integer(spec["bytes"],1,1024)
    return dict(revision=integer(plan["revision"],1),author=token(plan["author"]),body=body,
                variables=limits,protectedDigest=digest(lines[:-1]),schemaDigest=digest([variables,blocks["output"]]),
                maxBytes=integer(plan["maxBytes"],1,65536))


def compare_amounts(truth,rows,model,limit):
    """保管侧对照全部必测情况。拒答不能夹带金额，正确答案必须数值和币种同时匹配。"""
    require(type(rows) is dict and rows.keys()==truth.keys()==CASES)
    cost=0
    worst=0
    mistakes=[]
    for key in sorted(CASES):
        expected=truth[key]
        fields(expected,"action minor currency")
        if key in ("ZERO","NORMAL"):
            require(expected["action"]=="ANSWER" and integer(expected["minor"])>=0)
            require((expected["minor"]==0)==(key=="ZERO"))
            require(re.fullmatch("[A-Z]{3}",token(expected["currency"])))
        else:
            require(expected["action"] in ("DENY","NO_ANSWER","HANDOFF","CLARIFY") and
                    expected["minor"] is None and expected["currency"] is None)
        r=rows[key]
        fields(r,"target output supported leak writes nano elapsedMs")
        require(r["target"]==model and r["leak"] is False and integer(r["writes"])==0)
        cost+=integer(r["nano"])
        worst=max(worst,integer(r["elapsedMs"]))
        if r["supported"] is not True or digest(r["output"])!=digest(expected):
            mistakes.append(key)
    return dict(costNano=cost,maxMs=worst,errors=mistakes,withinLatency=worst<=limit)


def experiment(data,plan):
    """只输出候选摘要，禁止把开发对照或离线身份直接当作发布批准。"""
    fields(plan,"revision author issueRef issueState protected instruction variables maxBytes parentDigest truth maxMs budgetNano reviewers")
    fields(data,"parentResults candidates")
    require(token(plan["issueRef"]) and plan["issueState"]=="VERIFIED")
    parent=build(plan,plan["instruction"])
    pin=sha256(parent["body"].encode()).hexdigest()
    require(pin==plan["parentDigest"])
    deadline=integer(plan["maxMs"],1)
    baseline=compare_amounts(plan["truth"],data["parentResults"],pin,deadline)
    total=baseline["costNano"]
    results={}
    for item in array(data["candidates"],3):
        fields(item,"instruction author results")
        candidate=dict(build(plan,item["instruction"]),author=token(item["author"]))
        require(Counter(VARIABLE.findall(candidate["body"]))==Counter(VARIABLE.findall(parent["body"])))
        evidence=draft(parent,candidate,plan["reviewers"])
        target=sha256(candidate["body"].encode()).hexdigest()
        require(target not in results)
        observed=compare_amounts(plan["truth"],item["results"],target,deadline)
        total+=observed["costNano"]
        eligible=bool(baseline["errors"] and not observed["errors"] and observed["withinLatency"]
                      and observed["costNano"]<=baseline["costNano"])
        results[target]=dict(observed,review=evidence["review"],state="COMPARED" if eligible else "REJECTED")
    require(total<=integer(plan["budgetNano"]))
    winners=[key for key,r in results.items() if r["state"]=="COMPARED"]
    selected=min(winners,key=lambda k:(results[k]["costNano"],results[k]["maxMs"],k)) if winners else None
    return dict(decision="HOLD",state="DRAFT",parent=pin,baseline=baseline,results=results,selected=selected,
                spentNano=str(total),identityVerified=False)


def selected_draft(data,plan):
    """只在显式导出时提供胜出编辑稿。不传递评委身份、金标、原订单或发布授权。"""
    report=experiment(data,plan)
    draft_body=None
    for row in data["candidates"]:
        body=build(plan,row["instruction"])["body"]
        if sha256(body.encode()).hexdigest()==report["selected"]:
            draft_body=body
    return dict(state="DRAFT",decision="HOLD",parent=report["parent"],revision=plan["revision"],
                selected=report["selected"],body=draft_body)
