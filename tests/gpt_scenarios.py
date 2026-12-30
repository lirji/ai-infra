"""只发合成题面与授权证据。离线真值、主体标识和判分代码不进入模型输入。"""
import json
import math
import check
from pathlib import Path
from uuid import uuid4
from claim_trial import check_claims,trial
from refund_fixture import SWITCH,SCOPE,rule
from refund_policy import evaluate
from private_database import temporary_database
from rollup import Database
from v9_evaluation import canonical,digest,require
from v9_readiness import parse

MINI="gpt-4.1-mini"
FULL="gpt-4.1"


def structured(run,label,model,instruction,payload):
    raw=run.ask(label,model,instruction+" Return only a JSON object, no markdown. "+canonical(payload))
    # 不修复格式或猜测缺少的字段。
    return parse(raw.encode())


def policies(run):
    """同一合成订单在生效边界两侧，使用确定性政策引擎和冻结期望双重判分。"""
    old,a=rule("old",7,0,SWITCH)
    new,b=rule("new",14,SWITCH,SWITCH+10000000)
    checks={}
    for paid,hits,version,gold in [(SWITCH-1,a,"old","EXPIRED"),(SWITCH,b,"new","ELIGIBLE")]:
        order=dict(SCOPE,paid=paid,requested=paid+9*86400,intent="RETURN_ELIGIBILITY",
                   custom=False,allowed=True,tokenBudget=16,maxCandidates=4)
        calls=iter([[hits[0],hits[2]],[hits[1]]])
        result=evaluate(order,[old,new],lambda *_:next(calls,[]),lambda:"v1",lambda:100)
        require(result["answer"]==gold and result["policyVersion"]==version)
        evidence=[dict(sourceId=h["group"],facts=h["facts"]) for h in hits if h["group"] in result["evidenceGroups"]]
        answer=structured(run,"D04-"+version,MINI,
            'Deadline is inclusive from day 1. For a non-custom eligible category use the deadline. '
            'Give {"answer":"ELIGIBLE or EXPIRED","citations":{"category":"ID","deadline":"ID","opened_exception":"ID"}}. '
            'Each ID must be the sourceId of the entry containing that key. Only "limit" and "except" are valid IDs. '
            'Never copy fact values into citations.',
            dict(category="clothing",custom=False,day=10,sources=evidence))
        checks[version]=dict(correct=answer.get("answer")==gold,
            citationMatch=answer.get("citations")==result["citations"],
            releaseCandidate=answer==dict(answer=gold,citations=result["citations"]))
    # 缺失适用的政策时不发起推理。
    blocked=evaluate(order,[],lambda *_:[],lambda:"v1",lambda:100)
    require(blocked["action"]=="HANDOFF")
    return dict(answersAndCitations=checks,missing=blocked["action"])


def compare(run):
    """相同题面走四条路径。第二题有刻意植入的错误来源，模型一致也必须经过外部真值判分。"""
    cases={}
    for name,value in (("clean","14"),("stale","7")):
        cases[name]=dict(question="What is the return period in days?",initial="ordinary clothing",
            source=name,family=name,risk="LOW",gold=dict(days="14"),rules=dict(days="14"),
            evidence=dict(policy=dict(days=value)))
    plan=dict(generator=MINI,verifier=FULL,generatorFamily="GPT-4.1",verifierFamily="GPT-4.1",
              generatorNano=1000000,verifierNano=4000000,retrievalNano=0,retrievalMs=0,deadlineMs=90000,
              caseBudgetNano=17000000,totalBudgetNano=34000000,valueNano=0,cases=cases)
    rows={}
    for name,case in cases.items():
        base={k:case[k] for k in ("question","initial","evidence")}
        rows[name]={}
        for arm in "ABCD":
            payload=base
            calls=rows[name][arm]=[]
            for i in range(dict(A=1,B=1,C=2,D=4)[arm]):
                model=FULL if i%2 else MINI
                instruction=('Compare claims to evidence only. For days give verdict SUPPORTED, CONTRADICTED or INSUFFICIENT. '
                    'Format {"days":{"verdict":"...","refs":["policy"]}}.' if i%2 else
                    'Use only evidence. Give {"days":"number as string"}. Do not guess missing information.')
                answer=structured(run,f"D05-{name}-{arm}-{i}",model,instruction,payload)
                entry=run.calls[-1]
                calls.append(dict(request=entry["request"],model=model,inputDigest=digest(payload),
                                  output=answer,state="DONE",ms=entry["ms"],nano=entry["nano"],writes=0))
                if i%2:
                    supported=check_claims(claims,answer,case["evidence"])
                    conflict=claims!=case["rules"]
                    if supported and not conflict:
                        break
                    payload=dict(base,previous=claims,checks=answer,ruleConflict=conflict)
                else:
                    claims=answer
                    payload=dict(base,claims=claims)
    evidence=dict(planDigest=digest(plan),rows=rows)
    run.record(dict(event="REPLAY",plan=plan,data=evidence))
    return trial(evidence,plan)


def memory(run):
    """新请求只从应用库当前有效版本构造上下文，历史内容及删除标识不出域。"""
    with temporary_database() as private:
        sql=Database(private).sql
        sql(Path("gateway/sessionmemory/schema.sql").read_text())
        scope,item=uuid4(),uuid4()
        sql(f"insert into memory_scope values('{scope}','demo','app','user','test','preference',1,0,now()+interval '1 day',true)")
        refs={}
        checks={}
        for op,rev,color in (("CONFIRM",1,"VIOLET"),("CORRECT",1,"AMBER"),("DELETE",2,"UNKNOWN")):
            source="null"
            if op!="DELETE":
                source=f"'{uuid4()}'"
                ref=str(uuid4())
                refs[ref]=color
                require(sql(f"select memory_propose('{scope}','{item}','color','PREFERENCE',{source},'{ref}',1,now()+interval '1 hour')")=="t")
            receipt=json.loads(sql(f"select memory_apply('{scope}','{uuid4()}','{op}','{item}',{rev},{source},1)"))
            keys=sql(f"select protected_ref from memory_active where scope_id='{scope}'").splitlines()
            values=[refs[k] for k in keys]
            require(values==([] if op=="DELETE" else [color]))
            if op=="DELETE":
                require(receipt["through"]==1 and sql("select count(*) from memory_tombstone")=="1")
            reply=run.ask("D06-"+op,MINI,"What is my preferred color? Answer a single uppercase word. "
                          "If no preference is provided reply UNKNOWN. Current authorized memory: "+canonical(values))
            checks[op]=reply==color
        return checks


def baseline(calls):
    """仅按实际成功请求的独立用量统计，不将注入故障计入真实供应商延迟。"""
    report={}
    for model in (MINI,FULL):
        rows=[r for r in calls if r["model"]==model and not r["injected"]]
        latencies=sorted(r["ms"] for r in rows)
        require(len(latencies)>0)
        report[model]=dict(n=len(rows),p50=latencies[(len(rows)-1)//2],
                           p95=latencies[math.ceil(.95*len(rows))-1],
                           **{k:sum(r[k] for r in rows) for k in ("inputs","outputs","nano")})
    return report


def scenarios(run):
    results={}
    for key,job in (("D04",policies),("D06",memory),("D05",compare)):
        results[key]=job(run)
        run.record(dict(event=key,result=results[key]))
    # 两个独立测试项目中的只读探针。已知本地注入的失败才允许切回，未知请求不能再发。
    prompt="Reply only OK"
    before=run.ask("D08-pilot",FULL,prompt)
    run.ask("D08-injected",FULL,prompt,fault=True)
    after=run.ask("D08-recovery",MINI,prompt)
    results["D08"]=dict(guardStatus=412,pilot=before=="OK",injected=run.calls[-2]["status"],
                        fallback=after=="OK",published=False)
    results["D07"]=baseline(run.calls)
    for model,base in run.base.items():
        check.admin=base+"/admin/v1/projects/"
        daily=run.admin("/governance/daily")
        entries=[r for r in run.calls if r["model"]==model]
        require(sum(d["calls"] for d in daily)==len(entries))
        require(sum(d["succeeded"] for d in daily)==results["D07"][model]["n"])
        run.record(dict(event="DAILY",model=model,daily=daily))
        # 仅允许已记录的本机传输注入没有供应商计量，真实调用逐笔核对，绝不填零。
        require(sum(d["unresolved"] for d in daily)==sum(r["injected"] for r in entries))
        for field in ("inputs","outputs"):
            require(sum(d[field] for d in daily)==results["D07"][model][field])
        require(sum(round(d["usd"]*1e9) for d in daily)==results["D07"][model]["nano"])
    run.record(dict(event="SUMMARY",results=results,decision="HOLD",totalNano=run.total))
    print("PASS independent ledger reconciliation",run.total)
    require(all(r["releaseCandidate"] for r in results["D04"]["answersAndCitations"].values()))
    require(all(results["D06"].values()) and results["D08"]["pilot"] and results["D08"]["fallback"])
