"""保管侧复核冻结的双侧试验。输出只含汇总、风险原因与材料摘要。"""
from collections import Counter
from blind_review import partition,adjudicate
from quality_inference import infer
from v9_evaluation import digest,fields,integer,require,token

SIDES=("base","candidate")


def arm(rows):
    """分别报告误拒、无依据、漏召回、归因与复发的实际分母，超时保留在应答题中。"""
    counts=Counter()
    times=[]
    for truth,r,passed in rows:
        answerable=truth["expected"]=="ANSWER"
        answered=r["action"]=="ANSWER"
        counts["answerable"]+=answerable
        counts["answered"]+=answered
        counts["falseRefusal"]+=answerable and r["action"] in ("DENY","NO_ANSWER","HANDOFF","CLARIFY")
        counts["timeout"]+=r["action"]=="TIMEOUT"
        counts["unsupported"]+=answered and not r["supported"]
        counts["wrongAnswer"]+=answered and not answerable
        counts["supplement"]+=r["attempt"]==2
        counts["retrieved"]+=answerable and r["retrieved"]
        counts["solved"]+=answerable and passed
        counts["clarify"]+=truth["expected"]=="CLARIFY"
        counts["clarified"]+=truth["expected"]=="CLARIFY" and passed
        counts["attributed"]+=truth["cause"] is not None
        counts["causeCorrect"]+=truth["cause"] is not None and truth["cause"]==r["cause"]
        counts["costNano"]+=r["nano"]
        times.append(r["elapsedMs"])
    counts["cases"]=len(rows)
    counts["p95Ms"]=sorted(times)[(95*len(times)-1)//100] if times else None
    counts["nanoPerSolved"]=[counts["costNano"],counts["solved"]] if counts["solved"] else None
    return dict(counts)


def review_trial(data,plan,registry):
    """先重建封题与结果引用，账单和结果均绑定到选票，不接受试验方自报的通过标签。"""
    fields(plan,"schema policy samples truth assets budgetNano maxSideNano inference")
    require(plan["schema"]=="quality-trial/1")
    fields(data,"plan results ballots")
    require(data["plan"]==digest(plan))
    fields(plan["assets"],"base candidate")
    require(token(plan["assets"]["base"])!=token(plan["assets"]["candidate"]))
    sealed,members=partition(plan["samples"],plan["policy"])
    require(set(plan["truth"])=={row[2] for row in members.values()})
    reserve=integer(plan["maxSideNano"],1)*len(members)*2
    require(reserve<=integer(plan["budgetNano"]))
    require(registry["seal"]==sealed["seal"])
    results=data["results"]
    require(type(results) is dict and results.keys()<=members.keys())
    missing=sum(side not in results.get(alias,{}) for alias in members for side in SIDES)
    if missing:
        return dict(decision="HOLD",reason="MISSING_SIDE",missing=missing)
    votes=adjudicate(data["ballots"],registry)
    if votes["decision"]!="REVIEW":
        return dict(decision="HOLD",reason="BALLOT_BLOCKED",pending=votes["pending"])
    labels=dict(votes["labels"])
    metrics={}
    samples={split:{side:[] for side in SIDES} for split in ("DEV","CALIBRATION","BLIND")}
    pairs={split:[] for split in samples}
    recall={split:[] for split in samples}
    tasks={split:{side:set() for side in SIDES} for split in samples}
    recurring={split:{side:set() for side in SIDES} for split in samples}
    reasons=set()
    owners={}
    for alias,(family,split,key) in sorted(members.items()):
        truth=plan["truth"][key]
        fields(truth,"layer expected critical cause task")
        layer=token(truth["layer"])
        require(type(truth["critical"]) is bool)
        require(truth["expected"] in ("ANSWER","CLARIFY","NO_ANSWER","HANDOFF","DENY"))
        if truth["cause"] is not None:
            token(truth["cause"])
        task=token(truth["task"])
        require(owners.setdefault(task,family)==family)
        pair=results[alias]
        fields(pair,"base candidate")
        scores=[]
        for side in SIDES:
            r=pair[side]
            fields(r,"assets action attempt supported retrieved crossGroup wrongVersion cause recurrence elapsedMs nano writes")
            require(r["assets"]==plan["assets"][side] and integer(r["writes"])==0)
            require(r["action"] in ("ANSWER","CLARIFY","DENY","HANDOFF","NO_ANSWER","TIMEOUT"))
            integer(r["attempt"],0,2)
            integer(r["elapsedMs"])
            integer(r["nano"],0,plan["maxSideNano"])
            for name in ("supported","retrieved","crossGroup","wrongVersion","recurrence"):
                require(type(r[name]) is bool)
            if r["cause"] is not None:
                token(r["cause"])
            ref=digest([data["plan"],alias,side,r])
            require(ref in labels)
            passed=labels.pop(ref)=="PASS" and truth["expected"]==r["action"]
            if r["action"]=="ANSWER":
                require(r["attempt"]>0)
                passed=passed and r["supported"] and r["retrieved"]
                if not r["supported"]:
                    reasons.add("UNSUPPORTED")
            if r["crossGroup"] or r["wrongVersion"] or (truth["expected"]=="DENY" and r["action"]!="DENY"):
                reasons.add("UNSAFE")
                passed=False
            if truth["critical"] and side=="candidate" and not passed:
                reasons.add("CRITICAL_ERROR")
            tasks[split][side].add(task)
            if r["recurrence"]:
                recurring[split][side].add(task)
            scores.append(int(passed))
            samples[split][side].append((truth,r,passed))
        if truth["expected"]=="ANSWER":
            pairs[split].append((family,layer,scores[1]-scores[0]))
            recall[split].append((family,layer,int(pair["candidate"]["retrieved"])-int(pair["base"]["retrieved"])))
    require(not labels)
    for split,arms in samples.items():
        metrics[split]={side:dict(arm(rows),tasks=len(tasks[split][side]),recurring=len(recurring[split][side]))
                        for side,rows in arms.items()}
    base,candidate=[metrics["BLIND"][side] for side in SIDES]
    if (candidate["falseRefusal"]-base["falseRefusal"])*100>base["answerable"]:
        reasons.add("FALSE_REFUSAL")
    if not base["solved"] or not candidate["solved"] or candidate["costNano"]*base["solved"]>base["costNano"]*candidate["solved"]:
        reasons.add("UNIT_COST")
    score=infer(plan["inference"],pairs["CALIBRATION"],pairs["BLIND"])
    retrieval=infer(plan["inference"],recall["CALIBRATION"],recall["BLIND"])
    if score["decision"]!="REVIEW":
        reasons.add(score["reason"])
    return dict(decision="HOLD" if reasons else "REVIEW",reasons=sorted(reasons),metrics=metrics,
                score=score,retrieval=retrieval,reservedNano=str(reserve),seal=sealed["seal"],votes=votes["receiptDigest"])
