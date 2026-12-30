"""从原任务清单重建核对范围。只统计独立验收证据，不能替代签批。"""
from collections import Counter,defaultdict
import csv
from pathlib import Path

from quality_review import reviewers_for
from v9_evaluation import array,canonical,digest,fields,integer,require,token

DIMS=("功能","数据与恢复","权限与风险","跨系统","业务与性能","运行与退回")
ITEMS=[f"A{i:02d}" for i in range(1,21)]
SAMPLES=("正常","拒绝","重开","迟到费用","失租","恢复")
ENVIRONMENTS=("SYNTHETIC","ISOLATED","ENTERPRISE","HARDWARE","OFFSITE")


# 普通隔离环境可验证流程。目标卡测量和断源恢复须分别有对应环境的回执。
FIELD_ENVIRONMENTS={"W09.01":"HARDWARE","W09.02":"HARDWARE","W10.07":"OFFSITE","W10.08":"OFFSITE"}


def inventory():
    path=Path(__file__).resolve().parents[1]/"docs/ai-expansion/delivery/BACKLOG.csv"
    with path.open(encoding="utf-8-sig",newline="") as f:
        rows=list(csv.DictReader(f))
    tasks={r["任务编号"]:r for r in rows}
    require(len(tasks)==len(rows)==75 and sum(int(r["估算人日"]) for r in rows)==600)
    risks={k for r in rows for k in r["风险与演练"].split()}
    require(risks=={f"{k}{i}" for k,n in zip("DPMCFGJ",(7,8,11,8,8,5,8)) for i in range(1,n+1)})
    required=set(tasks)|risks|{f"{a}-{d}" for d in (*DIMS,"P","F") for a in ITEMS}
    required.update("抽核-"+k for k in SAMPLES)
    return tasks,required


def verdict(states):
    for state in ("FAIL","BLOCKED","NOT_RUN"):
        if state in states:
            return state
    return "PASS"


def audit(data,plan,now):
    tasks,required=inventory()
    fields(plan,"baseline scope revision cases approvals")
    fields(data,"planDigest observations")
    require(plan["baseline"]==digest(tasks) and data["planDigest"]==digest(plan))
    token(plan["scope"])
    token(plan["revision"])
    cases=plan["cases"]
    require(type(cases) is dict and type(plan["approvals"]) is dict)
    grouped=defaultdict(list)
    environments=defaultdict(Counter)
    seen=set()
    stale=0
    runs=set()
    for name,case in cases.items():
        token(name)
        fields(case,"group environment expected binding")
        require(case["group"] in required and case["environment"] in ENVIRONMENTS)
        require(type(case["expected"]) is dict and case["expected"])
        token(case["binding"])
        grouped[case["group"]].append(name)
    status=dict.fromkeys(cases,"NOT_RUN")
    for row in array(data["observations"],10000,0):
        fields(row,"case run binding environment executor reviewer start end actual pending evidence blocker")
        name=row["case"]
        require(name in cases and name not in seen)
        seen.add(name)
        case=cases[name]
        reviewers_for([row["executor"],row["reviewer"]])
        require(integer(row["start"])<=integer(row["end"])<=now)
        env=row["environment"]
        require(env==case["environment"])
        ticket=plan["approvals"][token(row["run"])]
        require(row["run"] not in runs)
        runs.add(row["run"])
        fields(ticket,"digest expires")
        require(ticket["digest"]==digest(row))
        pending=integer(row["pending"])
        if row["binding"]!=case["binding"] or integer(ticket["expires"])<=now:
            stale+=1
            continue
        if row["actual"] is None:
            fields(row["blocker"],"owner missing disabled resume")
            for v in row["blocker"].values():
                token(v)
            status[name]="BLOCKED"
        else:
            require(row["blocker"] is None and type(row["actual"]) is dict)
            refs=[token(v) for v in array(row["evidence"],100)]
            require(len(refs)==len(set(refs)))
            if case["group"].endswith("-跨系统"):
                require(len(refs)>=2)
            status[name]="PASS" if not pending and digest(row["actual"])==digest(case["expected"]) else "FAIL"
    for key,s in status.items():
        environments[cases[key]["environment"]][s]+=1
    result={g:verdict([status[k] for k in grouped[g]]) if grouped[g] else "NOT_RUN" for g in sorted(required)}
    # 前置任务不满足时不核销下游人日。支持清单之外排序，遇到循环拒绝计算。
    overall=verdict(result.values())
    earned=set()
    pending=set(tasks)
    while pending:
        progressed=set()
        for key in pending:
            deps=set(tasks[key]["依赖任务"].split())-{"无"}
            require(deps<=tasks.keys())
            if deps & pending:
                continue
            progressed.add(key)
            checks=tasks[key]["风险与演练"].split()
            if key=="W11.03" and overall!="PASS":
                continue
            if result[key]=="PASS" and deps<=earned and all(result[k]=="PASS" for k in checks):
                earned.add(key)
        require(progressed)
        pending-=progressed
    item_results={}
    for item in ITEMS:
        groups={f"{item}-{key}" for key in (*DIMS,"P","F")}
        for task in tasks.values():
            if item in task["能力"].split():
                groups.update(task["风险与演练"].split())
        item_results[item]=verdict([result[k] for k in groups])
    # 合成与隔离证据单列。群组齐全也不能代替正式环境、真实签名或业务授权。
    # 任何一组只有合成观测时不能由其他组的正式回执替代。联合演练可在隔离环境验收。
    def covered(group):
        target=("ENTERPRISE","OFFSITE","HARDWARE") if group.endswith(tuple("-"+d for d in DIMS)) else ENVIRONMENTS[1:]
        if group in FIELD_ENVIRONMENTS:
            target=(FIELD_ENVIRONMENTS[group],)
        return any(cases[k]["environment"] in target and status[k]=="PASS" for k in grouped[group])
    gaps=sorted(group for group in required if not covered(group))
    independent=not gaps
    return dict(decision="REVIEW" if independent and overall=="PASS" else "HOLD",overall=overall,
                groups=result,coverageGaps=gaps,independentCoverage=independent,stale=stale,environments=environments,items=item_results,
                dimensions={d:Counter(result[f"{a}-{d}"] for a in ITEMS) for d in DIMS},
                passedItems=sum(v=="PASS" for v in item_results.values()) if independent else None,
                matchedDays=sum(int(tasks[k]["估算人日"]) for k in earned),totalDays=600,
                matchedTasks=sorted(earned),unmatchedTasks=sorted(tasks.keys()-earned),releaseAllowed=False)


if __name__=="__main__":
    tasks,groups=inventory()
    print(canonical(dict(baseline=digest(tasks),groups=sorted(groups),tasks=len(tasks),days=600)))
