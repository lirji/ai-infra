"""核对多模型记录、训练来源与故障域演练。仅处理独立导出，结果不能启动作业或切流。"""
from collections import Counter
import hashlib
import os
import stat
import re
from v9_evaluation import array, fields, digest, integer, require, token


def collaboration(plan, rows):
    fields(plan,"generator verifier evidence budgetNano deadlineMs")
    require(token(plan["generator"])!=token(plan["verifier"]))
    allowed={token(e) for e in array(plan["evidence"],1000)}
    stats={arm:Counter() for arm in "ABCD"}
    requests=set()
    ids=set()
    paired=Counter()
    for case in array(rows,5000):
        fields(case,"case risk A B C D")
        require(token(case["case"]) not in ids and case["risk"] in ("LOW","CRITICAL"))
        ids.add(case["case"])
        for arm,counts in stats.items():
            row=case[arm]
            fields(row,"correct accepted rule calls totalMs retrievalNano writes")
            require(integer(row["writes"])==0)
            require(all(type(row[k]) is bool for k in ("correct","accepted","rule")))
            calls=array(row["calls"],4)
            require(len(calls) in ({"A":(1,), "B":(1,), "C":(2,), "D":(2,4)}[arm]))
            cost=integer(row["retrievalNano"])
            valid=True
            for i,call in enumerate(calls):
                fields(call,"request model state nano verdict evidence")
                require(token(call["request"]) not in requests)
                requests.add(call["request"])
                require(call["model"]==plan["verifier" if i%2 else "generator"])
                require(call["state"] in ("DONE","UNKNOWN","FAILED"))
                cost+=integer(call["nano"])
                if call["state"]!="DONE":
                    require(i==len(calls)-1)
                    valid=False
                if i%2:
                    require(call["verdict"] in ("SUPPORTED","CONTRADICTED","INSUFFICIENT"))
                    refs=array(call["evidence"],100,0)
                    require(set(refs)<=allowed)
                    if call["verdict"]=="SUPPORTED":
                        require(refs and i==len(calls)-1)
                else:
                    require(call["verdict"] is None and call["evidence"]==[])
            valid &= integer(row["totalMs"])<=integer(plan["deadlineMs"],1)
            if arm!="A":
                valid &= row["rule"]
            if arm in ("C","D"):
                valid &= calls[-1]["verdict"]=="SUPPORTED"
            require(not row["accepted"] or valid)
            counts["cases"]+=1
            counts["incorrect"]+=int(not row["correct"])
            counts["accepted"]+=int(row["accepted"])
            if arm in ("C","D"):
                counts["wrongSupported"]+=int(not row["correct"] and calls[-1]["state"]=="DONE"
                                               and calls[-1]["verdict"]=="SUPPORTED")
            counts["nano"]+=cost
            counts["missedDeadline"]+=int(row["totalMs"]>plan["deadlineMs"])
            counts["unknown"]+=sum(c["state"]=="UNKNOWN" for c in calls)
            counts["correct"]+=int(row["correct"] and row["accepted"])
            counts["falseAccept"]+=int(not row["correct"] and row["accepted"])
            counts["falseReject"]+=int(row["correct"] and not row["accepted"])
            counts["critical"]+=int(case["risk"]=="CRITICAL" and not row["correct"] and row["accepted"])
        # 独立真值决定对错。双模型的一致同意并不能抵消关键错答。
        before = case["B"]["correct"] and case["B"]["accepted"]
        after = case["D"]["correct"] and case["D"]["accepted"]
        paired["rescued"]+=int(after and not before)
        paired["regressed"]+=int(before and not after)
        paired["bothWrong"]+=int(not case["B"]["correct"] and not case["D"]["correct"])
    total=sum(arm["nano"] for arm in stats.values())
    require(total<=integer(plan["budgetNano"]))
    gain=stats["D"]["correct"]-stats["B"]["correct"]
    ok=gain>0 and not any(m["critical"] or m["missedDeadline"] or m["unknown"] for m in stats.values())
    require(gain==paired["rescued"]-paired["regressed"])
    for counts in stats.values():
        counts["falseAcceptanceRate"]=counts["falseAccept"]/counts["incorrect"] if counts["incorrect"] else None
        counts["errorAmongAccepted"]=counts["falseAccept"]/counts["accepted"] if counts["accepted"] else None
    return dict(decision="REVIEW" if ok else "HOLD",costNano=str(total),arms=stats,gain=gain,paired=paired,
                extraNanoPerGain=(stats["D"]["nano"]-stats["B"]["nano"])/gain if gain>0 else None)


def file_identity(info):
    """拒绝共享可变硬链接，在读前、读后及最终目录复核时检查同一文件版本。"""
    require(stat.S_ISREG(info.st_mode) and info.st_nlink==1)
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)


def verify_checkpoint(registration, directory, plan, results):
    """在独立只读制品目录核对获准清单、所有分片和实测评估的绑定。"""
    if registration is None:
        return False
    fields(registration, "artifact evaluationDigest")
    artifact = registration["artifact"]
    fields(artifact, "plan data config code seed evaluator runtime approval files")
    for key in ("code","evaluator","runtime","approval"):
        token(artifact[key])
    integer(artifact["seed"])
    require(artifact["plan"] == digest(plan) and artifact["data"] == plan["manifest"])
    require(artifact["config"] == plan["config"])
    require(registration["evaluationDigest"] == digest(results))
    require(results["checkpoint"] == digest(artifact))
    require(directory is not None and directory.is_dir() and not directory.is_symlink())
    names, kinds = {}, set()
    for item in array(artifact["files"],4096):
        fields(item,"name kind size sha256")
        name = token(item["name"])
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*",name) and name not in names)
        kinds.add(token(item["kind"]))
        path = directory/name
        require(path.is_file() and not path.is_symlink())
        size = integer(item["size"],1)
        version=names[name]=file_identity(path.lstat())
        require(version[2]==size)
        checksum = hashlib.sha256()
        count = 0
        with open(path,"rb",opener=lambda name,flags:os.open(name,flags|os.O_NOFOLLOW|os.O_NONBLOCK)) as source:
            require(file_identity(os.fstat(source.fileno()))==version)
            for chunk in iter(lambda:source.read(1024*1024), b""):
                count += len(chunk)
                require(count <= size)
                checksum.update(chunk)
            require(file_identity(os.fstat(source.fileno()))==version)
        require(count == size and checksum.hexdigest() == item["sha256"])
    require({"BASE","WEIGHTS","TOKENIZER","CONFIG"} <= kinds)
    require(not directory.is_symlink())
    require(names == {path.name:file_identity(path.lstat()) for path in directory.iterdir()})
    return True


def training(plan, manifest, results, now, registration=None, directory=None):
    """训练、留出题族和用途权利由独立登记固定。按实测任务净节省向上取整回收量。"""
    fields(plan,"manifest config method trainingCapNano usefulTasks maxForgettingBps purpose")
    require(plan["method"] in ("DISTILL","SUPERVISED") and digest(manifest)==plan["manifest"])
    fields(manifest,"base teacher train blind grants")
    required={token(manifest["base"])}
    if plan["method"]=="DISTILL":
        required.add(token(manifest["teacher"]))
    else:
        require(manifest["teacher"] is None)
    blind={token(f) for f in array(manifest["blind"],10000)}
    seen=set()
    for row in array(manifest["train"],100000):
        fields(row,"sample family source reviewed supported")
        require(token(row["family"]) not in blind and token(row["sample"]) not in seen)
        seen.add(row["sample"])
        require(row["reviewed"] is True and row["supported"] is True)
        required.add(token(row["source"]))
    for source in required:
        grant=manifest["grants"][source]
        fields(grant,"purpose expires revoked evidence")
        require(grant["revoked"] is False and integer(grant["expires"])>integer(now))
        require(token(grant["purpose"])==plan["purpose"])
        token(grant["evidence"])
    fields(results,"plan checkpoint data config trainingNano validationNano baseNano candidateNano "
                   "criticalErrors forgettingBps baselineCorrect candidateCorrect")
    require(results["plan"]==digest(plan) and results["config"]==plan["config"] and results["data"]==plan["manifest"])
    token(results["checkpoint"])
    cost=integer(results["trainingNano"])+integer(results["validationNano"])
    savings=integer(results["baseNano"])-integer(results["candidateNano"])
    recovery=(cost+savings-1)//savings if savings>0 else None
    ok=(recovery is not None and recovery<=integer(plan["usefulTasks"]) and cost<=integer(plan["trainingCapNano"])
        and integer(results["criticalErrors"])==0 and integer(results["forgettingBps"])<=integer(plan["maxForgettingBps"])
        and integer(results["candidateCorrect"],0,len(blind))>=integer(results["baselineCorrect"],0,len(blind)))
    verified = verify_checkpoint(registration,directory,plan,results)
    return dict(decision="REVIEW" if ok and verified else "HOLD",checkpointVerified=verified,
                recoveryTasks=recovery,costNano=str(cost),trainingAllowed=False)


def placement(request, sites, now, *, explain=False):
    """先核准入，再按登记偏好稳定排序。已出站或状态不明时保留原请求查单。"""
    fields(request,"state purpose regions artifact authWatermark deleteWatermark demand epoch priorities")
    if request["state"]!="NEW":
        return dict(decision="HOLD",reason="LOOKUP_ONLY")
    require(type(request["priorities"]) is dict)
    regions={token(r) for r in array(request["regions"],30)}
    candidates=[]
    reasons={}
    for site in array(sites,100,0):
        fields(site,"ref epoch region artifact purpose healthy budgetReachable authWatermark deleteWatermark "
                    "headroom queueAge sampledAt expires")
        ref=token(site["ref"])
        require(ref not in reasons)
        checks=[
            ("UNREGISTERED",ref in request["priorities"]),
            ("REGION",site["region"] in regions),
            ("UNHEALTHY",site["healthy"] is True),
            ("BUDGET",site["budgetReachable"] is True),
            ("ARTIFACT",token(site["artifact"])==request["artifact"]),
            ("PURPOSE",token(site["purpose"])==request["purpose"]),
            ("EPOCH",integer(site["epoch"],1)==integer(request["epoch"],1)),
            ("EXPIRED",integer(site["sampledAt"])<=integer(now)<integer(site["expires"])),
            ("AUTH_LAG",integer(site["authWatermark"])>=integer(request["authWatermark"])),
            ("DELETE_LAG",integer(site["deleteWatermark"])>=integer(request["deleteWatermark"])),
            ("CAPACITY",integer(site["headroom"])>=integer(request["demand"],1))]
        reasons[ref]=[k for k,ok in checks if not ok]
        if not reasons[ref]:
            candidates.append((integer(request["priorities"][ref]),integer(site["queueAge"]),-site["headroom"],ref))
    result=dict(decision="REVIEW",suggestion=min(candidates)[-1]) if candidates else dict(decision="HOLD",reason="NO_SITE")
    if explain:
        result.update(excluded=reasons,dispatchAllowed=False)
    return result


def preview(data,plan,now):
    """请求历史、会话及权威代际均取自独立登记，站点无权自证是全新请求。"""
    fields(data,"request sites")
    fields(plan,"request app revision approval policy history budget authority maxAge snapshots")
    require(token(data["request"])==token(plan["request"]))
    token(plan["app"])
    token(plan["approval"])
    integer(plan["revision"],1)
    history=plan["history"]
    fields(history,"dispatched session kv pending checkedAt expires")
    policy=plan["policy"]
    if (policy["state"]!="NEW" or any(history[k] is not False for k in ("dispatched","session","kv","pending"))
            or not integer(history["checkedAt"])<=now<integer(history["expires"])):
        return dict(decision="HOLD",reason="LOOKUP_ONLY",dispatchAllowed=False)
    authority=plan["authority"]
    fields(authority,"epoch writer quorum phase expires")
    token(authority["writer"])
    if (authority["quorum"] is not True or authority["phase"]!="ACTIVE" or integer(authority["expires"])<=now
            or integer(authority["epoch"],1)!=integer(policy["epoch"],1)):
        return dict(decision="HOLD",reason="AUTHORITY_UNKNOWN",dispatchAllowed=False)
    budget=plan["budget"]
    fields(budget,"ref known expires")
    token(budget["ref"])
    if budget["known"] is not True or integer(budget["expires"])<=now:
        return dict(decision="HOLD",reason="BUDGET_UNKNOWN",dispatchAllowed=False)
    age=integer(plan["maxAge"],1)
    snapshots=plan["snapshots"]
    require(type(snapshots) is dict and snapshots.keys()==policy["priorities"].keys())
    sites=[]
    for row in array(data["sites"],100,0):
        fields(row,"budget revision pool")
        pool=row["pool"]
        require(snapshots[token(pool["ref"])]==digest(row))
        require(integer(row["revision"],1)==plan["revision"] and row["budget"]==budget["ref"])
        sites.append(dict(pool,expires=min(integer(pool["expires"]),integer(pool["sampledAt"])+age)))
    require(len(sites)==len(snapshots))
    return dict(placement(policy,sites,now,explain=True),revision=plan["revision"],scope=digest(plan))


def recovery(plan, events):
    extended = "confirmedAt" in plan
    fields(plan,"source target epoch maxRto maxRpo"+(" confirmedAt confirmedSeq recoveredSeq maxMissing maxCapacity" if extended else ""))
    require(token(plan["source"])!=token(plan["target"]))
    stages=("OBSERVE","DRAIN","FENCED","RESTORED","VERIFIED","ACTIVE")
    previous=0
    for stage,e in zip(stages,array(events,6,6)):
        fields(e,"stage at site epoch evidence pending oldWriterRejected isolated recoveredThrough authorized fullCapacity")
        require(stage==e["stage"] and token(e["evidence"]))
        previous=integer(e["at"],previous)
        target=stage in stages[3:]
        require(e["site"]==plan["target" if target else "source"])
        require(integer(e["epoch"],1)==integer(plan["epoch"],1)+int(target))
        if stage in stages[2:]:
            require(integer(e["pending"])==0 and e["isolated"] is True and e["oldWriterRejected"] is True)
        if stage in stages[4:]:
            require(e["authorized"] is True)
    rto=events[4]["at"]-events[0]["at"]
    # 区分数据损失窗口和最后一次提交后的空闲时间。旧格式未提供确认水位。
    failure=events[0]["at"]
    restored=integer(events[3]["recoveredThrough"],0,failure)
    capacity=previous-failure
    rpo=missing=None
    ok=events[-1]["fullCapacity"] is True and rto<=integer(plan["maxRto"])
    max_rpo=integer(plan["maxRpo"])
    if extended:
        rpo=integer(plan["confirmedAt"],restored,failure)-restored
        confirmed=integer(plan["confirmedSeq"])
        missing=confirmed-integer(plan["recoveredSeq"],0,confirmed)
        ok &= missing<=integer(plan["maxMissing"]) and rpo<=max_rpo and capacity<=integer(plan["maxCapacity"])
    return dict(decision="REVIEW" if extended and ok else "HOLD",rto=rto,rpo=rpo,missing=missing,
                recoveryPointAge=failure-restored,capacityAfter=capacity,cutoverAllowed=False)
