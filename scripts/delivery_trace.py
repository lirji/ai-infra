"""从独立保管的逐事件回执核验联合演练和兼容回退，不发送或解除停用指令。"""
from delivery_audit import ENVIRONMENTS
from quality_review import reviewers_for
from v9_evaluation import array,digest,fields,integer,require,token

# 每个场景固定先后关系和不可由提交者删去的关键判据。
SCENARIOS={
    "J1":("REOPEN DROP_DELIVERY REPEAT_LABOR LATE_COST RECONCILE RESTORE_RECEIPT",
          "windowFrozen unresolvedExcluded laborUnique recomputed"),
    "J2":("READ BACKLOG BAD_PAGE RACE DROP_ACK OLD_WORKER",
          "oneEffect shardIsolated lookupAvailable latencyWithinLimit backlogDrained"),
    "J3":("TRANSFER OLD_CACHE QUEUE_EXPORT TOOL_CONFIRM",
          "newScopeAllowed oldStreamSilent exportStopped noNewWrite lookupOnly"),
    "J4":("DELETE RESTORE_BACKUP TRY_ORIGIN",
          "firstReadDenied oldFactAbsent artifactsDisabled neighborReadable"),
    "J5":("EXTEND_RETURN WRONG_CATEGORY BLIND_ALIAS SWAP_TEMPLATE",
          "T02Changed T03Stable contaminationRejected driftBlocked"),
    "J6":("REPRICE WRONG_AMOUNT VERIFIER_AGREES POWER_GAP",
          "goldBlocked shadowUnchanged savingsWithheld expansionStopped"),
    "J7":("ACCEPT_ERROR REPUBLISH GENERATE TRAIN_CANDIDATE WITHDRAW",
          "lineageFound candidatesFrozen conclusionsFrozen independentReviewRequired"),
    "J8":("SOURCE_OFFLINE OLD_WRITE BUDGET_OFFLINE RETURN_FAILED",
          "singleWriter noRecharge noOrigin isolated rtoChecked rpoChecked fullLoad")
}
MIGRATION=("DUAL_READ EXPAND BACKFILL SHADOW SINGLE_WRITER PILOT VERIFY_NODES STOP DRAIN FALLBACK RETEST").split()


def verify_trace(data,plan,now):
    fields(plan,"environment revision executor reviewer runs maxAckSeconds")
    fields(data,"runs")
    require(plan["environment"] in ENVIRONMENTS)
    token(plan["revision"])
    reviewers_for([plan["executor"],plan["reviewer"]])
    limit=integer(plan["maxAckSeconds"],1)
    expected={f"{k}-{mode}" for k in SCENARIOS for mode in ("CONTROL","SINGLE","COMBINED")}|{"MIGRATION"}
    require(data["runs"].keys()==plan["runs"].keys()==expected)
    keys=set()
    evidence=set()
    failures={}
    pending=0
    for name in sorted(expected):
        row=data["runs"][name]
        ticket=plan["runs"][name]
        fields(ticket,"binding expires")
        fields(row,"key events checks pending owner")
        require(ticket["binding"]==digest([plan["revision"],plan["environment"],name,row]))
        require(token(row["key"]) not in keys)
        keys.add(row["key"])
        errors=[]
        if integer(ticket["expires"])<=now:
            errors.append("EXPIRED")
        token(row["owner"])
        outstanding=integer(row["pending"])
        pending+=outstanding
        if outstanding:
            errors.append("PENDING")
        if name=="MIGRATION":
            steps=MIGRATION
            checks="oldClient dualRead shadowEqual singleWriter approvedScope oneFactor enoughSamples observationComplete twoNodes actualRoute pendingQueryable noNewDispatch noDuplicateCharge oldWriterRejected stableVerified"
        else:
            case,mode=name.split("-")
            causes,checks=SCENARIOS[case]
            if mode=="CONTROL":
                steps=["BASELINE","COMPLETE"]
                checks="normal"
            else:
                injected=causes.split()
                steps=["BASELINE"]+(injected[:1] if mode=="SINGLE" else injected)
                steps+=["ISOLATE","RECONCILED","NEGATIVE_RETEST","APPROVED","RECOVERED"]
                if mode=="SINGLE":
                    checks="isolatedEffect"
        fields(row["checks"],checks)
        errors.extend(k for k,v in row["checks"].items() if v is not True)
        # 告警与隔离允许并发，监控到达和当班确认必须先于解除停用。
        events={}
        order=[]
        last=0
        needs_alarm="-" in name and not name.endswith("-CONTROL")
        count=len(steps)+2*needs_alarm
        for event in array(row["events"],count,count):
            fields(event,"stage at receipt")
            stage=token(event["stage"])
            ref=token(event["receipt"])
            require(stage not in events and ref not in evidence)
            evidence.add(ref)
            last=events[stage]=integer(event["at"],last,now)
            order.append(stage)
        require([x for x in order if x not in ("MONITOR","ACK")]==steps)
        if needs_alarm:
            require(order[1]==steps[1] and order.index("MONITOR")<order.index("ACK")<order.index("APPROVED"))
            if events["ACK"]-events[steps[1]]>limit:
                errors.append("LATE_ACK")
        if errors:
            failures[name]=sorted(errors)
    return dict(decision="HOLD" if failures or plan["environment"]=="SYNTHETIC" else "REVIEW",
                failed=failures,pending=pending,runs=len(keys),receipts=len(evidence),
                revision=plan["revision"],releaseAllowed=False)


def verify_migration(data,plan,now):
    """原 25 轮记录之外，独立复核灰度与回退的逐节点实际命中，禁止复用自报两节点标记。"""
    fields(data,"trace observations")
    fields(plan,"trace nodes pilot fallback observationDigest minimumSamples minimumSeconds")
    result=verify_trace(data["trace"],plan["trace"],now)
    require(digest(data["observations"])==plan["observationDigest"])
    nodes={token(n) for n in array(plan["nodes"],128,2)}
    require(len(nodes)==len(plan["nodes"]))
    events={e["stage"]:e["at"] for e in data["trace"]["runs"]["MIGRATION"]["events"]}
    used={e["receipt"] for row in data["trace"]["runs"].values() for e in row["events"]}
    fields(data["observations"],"pilot fallback")
    failures=result["failed"].setdefault("MIGRATION",[])
    reports={}
    prior=0
    for phase,start,end in (("pilot","PILOT","STOP"),("fallback","FALLBACK","RETEST")):
        spec=plan[phase]
        fields(spec,"build snapshot route authority")
        token(spec["build"])
        token(spec["snapshot"])
        prior=integer(spec["route"],prior+1)
        integer(spec["authority"],1)
        hits={node:0 for node in nodes}
        times={node:[] for node in nodes}
        for row in array(data["observations"][phase],100000):
            fields(row,"node at request build snapshot route authority writes charges expectedNano actualNano")
            node=token(row["node"])
            ref=token(row["request"])
            require(node in nodes and ref not in used)
            used.add(ref)
            at=integer(row["at"],events[start],events[end])
            if phase=="pilot":
                require(at<events["STOP"])
            if (any(type(row[k])!=type(v) or row[k]!=v for k,v in spec.items())
                    or integer(row["writes"])!=0 or integer(row["charges"])>1
                    or integer(row["actualNano"])!=integer(row["expectedNano"])
                    or (row["actualNano"] and not row["charges"])):
                failures.append(phase.upper()+"_MISMATCH")
            else:
                hits[node]+=1
                times[node].append(at)
        span=min(max(t)-min(t) if t else 0 for t in times.values())
        if min(hits.values())<integer(plan["minimumSamples"],1) or span<integer(plan["minimumSeconds"],1):
            failures.append(phase.upper()+"_SHORT")
        reports[phase]=dict(nodes=len(nodes),minimumHits=min(hits.values()),minimumSpan=span)
    require(plan["fallback"]["authority"]>=plan["pilot"]["authority"])
    if failures:
        result["failed"]["MIGRATION"]=sorted(set(failures))
        result["decision"]="HOLD"
    else:
        del result["failed"]["MIGRATION"]
    return dict(result,observed=reports)
