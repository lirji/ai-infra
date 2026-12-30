"""从独立固定的小窗原件复算多窗综合费用。只汇总原始量，不平均窗口比率。"""
from collections import Counter
from task_economics import economics
from task_steps import pages
from task_value import PAGED,calculate
from v9_evaluation import array,fields,digest,integer,require,token,MAX_BYTES
from v9_readiness import parse,read,digest as raw_digest
from work_allocation import allocate


def pinned(path,pin,limit):
    raw=read(path,limit)
    require(raw_digest(raw)==pin)
    return parse(raw)


def consolidate(data,grant,root):
    plan=grant["portfolio"]
    fields(plan,"project tenant app start end cutoff windows tasks financeDigest")
    audited="chargePlan" in grant
    linked="operationPlan" in grant
    fields(data,"finance"+(" charges" if audited else "")+(" ledger" if linked else ""))
    events,meters,acknowledged={},{},{}
    source=data["finance"]
    require(digest(source)==plan["financeDigest"] and source["schema"]=="task-economics/1")
    require(integer(plan["project"],1)==grant["project"])
    require(root.is_dir() and not root.is_symlink())
    through=integer(plan["start"])
    cutoff=integer(plan["cutoff"])
    ids=set()
    expected={}
    tasks={}
    receipts=set()
    outcomes=set()
    logs=dict(schema="work-log/2",rows=[],allocations=[])
    counts=Counter()
    baseline=None
    total=seconds=0
    gaps=set()
    versions=[]
    for i,pin in enumerate(array(plan["windows"],200)):
        folder=root/str(i)
        require(folder.is_dir() and not folder.is_symlink())
        spec=pinned(folder/"spec",pin,4*1024**2)
        snap=pinned(folder/"cost",spec["snapshot"],4*MAX_BYTES)
        pub=spec["publication"]
        steps=spec["steps"]
        manifest=snap["manifest"]
        window=snap["data"]["window"]
        handling=spec["handling"]
        require(spec["finance"] is None and handling["schema"]=="work-log/2")
        require(steps["project"]==plan["project"] and manifest["tenant"]==token(plan["tenant"])
                and manifest["app"]==token(plan["app"]) and manifest["cutoff"]==cutoff)
        require(window["start"]==through)
        through=integer(window["end"],through+1,cutoff)
        # 仅接收严格分页且绑定业务送达的版本。仍走原步骤链、原运算器和每批 500 行限制。
        require(pub["schema"] in PAGED)
        delivery=spec["delivery"]
        signature=(manifest["mappingRevision"],manifest["policyRevision"],manifest["source"],
                   steps["source"],spec["definitionRevision"],spec["observationSeconds"],
                   handling["source"],handling["revision"],delivery["source"],delivery["schema"])
        baseline=baseline or signature
        require(signature==baseline)
        stream=pages(folder/"steps",steps,pub["pageDigests"],pub.get("packs"))
        if linked:
            for bill in snap["data"]["usage"]:
                meters[bill["id"]]=digest(bill)
            for proof in delivery["rows"]:
                require(acknowledged.setdefault(proof["requestId"],proof["operationRef"])==proof["operationRef"])
        report=calculate(snap,spec,stream,request_nodes=events if linked else None)
        require(report["calculator"] in ("episode-3","episode-4"))
        versions.append(report["version"])
        gaps.update(set(report["reasonCodes"])-{"FINANCE_GAP"})
        counts.update(report["counts"])
        for row in window["tasks"]:
            require(row["task"] not in tasks)
            tasks[row["task"]]=row["created"]
        # 同一请求、业务终态或送达凭据不能被两个创建窗重复列账。
        for values,seen in (({r["request"] for r in window["links"]},ids),
                            ({r["id"] for r in snap["data"]["outcomes"]},outcomes),
                            ({r["receiptRef"] for r in delivery["rows"]},receipts)):
            require(values.isdisjoint(seen))
            seen.update(values)
        # 原单窗允许同号同体重投。按请求号取一次，异体已由单窗核对拒绝。
        bills={r["id"]:r["nanoUsd"] for r in snap["data"]["usage"]}
        expected.update(bills)
        total+=sum(integer(n) for n in bills.values() if n is not None)
        seconds+=report["assistedSeconds"] or 0
        logs["rows"].extend(handling["rows"])
        logs["allocations"].extend(handling["allocations"])
    require(through==integer(plan["end"]) and len(tasks)==integer(plan["tasks"],1,100000))
    # 两个各自合法的工时窗仍可能重复使用同一人的秒数。缺跨窗分摊证据时禁止展示净收益。
    _,unknown,totals=allocate(logs,tasks,cutoff)
    if unknown or totals is None or sum(totals.values())!=seconds:
        gaps.add("LABOR_CONFLICT")
    extra={}
    if linked:
        from operation_ledger import crosscheck
        ledger=crosscheck(data["ledger"],grant["operationPlan"],plan,events,meters,acknowledged)
        extra["operationAudit"]=ledger
        if ledger["decision"]!="REVIEW":
            gaps.add("OPERATION_GAP")
    if audited:
        from task_charges import reconcile
        bill=reconcile(data["charges"],grant["chargePlan"],plan["project"],cutoff,{k:expected.get(k) for k in ids})
        extra["chargeAudit"]=bill
        if bill["differences"]:
            gaps.add("CHARGE_DIFFERENCE")
    metrics,reasons=economics(source,tasks,total,seconds,counts["matureSolved"],counts["aiOnly"],
                              counts["reopened"],counts["observed"],not gaps,portfolio=True)
    gaps.update(reasons)
    return dict(decision="HOLD" if gaps else "REVIEW",reasonCodes=sorted(gaps),counts=counts,
                versions=versions,requestCount=len(ids),**extra,**metrics)
