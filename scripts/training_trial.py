"""独立金标逐题重算三臂质量、遗忘和净回收，重新读取每次构建的实物。"""
from collections import Counter,defaultdict
from experiment_checks import verify_checkpoint
from inference_review import percentile,ratio
from v9_evaluation import fields,digest,integer,require,array,token

ARMS = ("BASE","DISTILL","SUPERVISED")


def evaluate(rows,cases):
    require(type(rows) is dict and rows.keys()==cases.keys())
    scores=defaultdict(Counter)
    cost=0
    latency=[]
    passed=set()
    for key,case in cases.items():
        result=rows[key]
        fields(result,"answer nano ms")
        right=token(result["answer"])==case["gold"]
        if right:
            passed.add(key)
        stats=scores[case["task"]]
        stats["total"]+=1
        stats["correct"]+=right
        stats["criticalErrors"]+=int(case["critical"] and not right)
        if case["set"]=="BLIND":
            cost+=integer(result["nano"])
            latency.append(integer(result["ms"],1))
        else:
            integer(result["nano"])
            integer(result["ms"],1)
    return dict(tasks=scores, inferenceNano=cost, p95Ms=percentile(latency,95)),passed


def compare(data, grant, directory, now):
    plan=grant["trainingPlan"]
    fields(plan,"parent purpose cases rights sources capNano usefulTasks forgettingBps repeatBps latencyMs seed")
    require(plan["purpose"]==grant["purpose"])
    fields(data,"planDigest arms")
    fields(data["arms"]," ".join(ARMS))
    require(data["planDigest"]==digest(plan) and directory.is_dir() and not directory.is_symlink())
    require({p.name for p in directory.iterdir()}==set(ARMS))
    cases=plan["cases"]
    require(type(cases) is dict and 0<len(cases)<=10000)
    sets={"BLIND":set(),"RETAIN":set()}
    families=set()
    for key,row in cases.items():
        fields(row,"family set task gold critical")
        require(type(row["critical"]) is bool and row["set"] in sets)
        sets[row["set"]].add(token(key))
        token(row["task"])
        token(row["gold"])
        family=token(row["family"])
        require(family not in families)
        families.add(family)
    blind,retain=sets.values()
    require(blind and retain)
    fields(plan["sources"],"DISTILL SUPERVISED")
    needed={token(plan["parent"])}
    for method,source in plan["sources"].items():
        fields(source,"teacher samples")
        if method=="DISTILL":
            needed.add(token(source["teacher"]))
        else:
            require(source["teacher"] is None)
        seen=set()
        for sample in array(source["samples"],100000):
            fields(sample,"id family source support")
            require(token(sample["family"]) not in families and token(sample["id"]) not in seen)
            seen.add(sample["id"])
            token(sample["support"])
            needed.add(token(sample["source"]))
    for ref in needed:
        right=plan["rights"][ref]
        fields(right,"purpose expires revoked evidence")
        require(right["purpose"]==plan["purpose"] and right["revoked"] is False
                and integer(right["expires"])>now and token(right["evidence"]))
    fields(grant["registrations"]," ".join(ARMS))
    reports={}
    builds=set()
    parent=token(plan["parent"])
    for name in ARMS:
        arm=data["arms"][name]
        fields(arm,"dataNano trainingNano validationNano adaptationNano retrainNano overheadNano runs")
        one_time=sum(integer(arm[k]) for k in ("dataNano","trainingNano","validationNano","adaptationNano","retrainNano"))
        if name=="BASE":
            require(one_time==0)
        root=directory/name
        require(root.is_dir() and not root.is_symlink() and {p.name for p in root.iterdir()}=={"0","1"})
        registrations=array(grant["registrations"][name],2,2)
        outputs=[]
        for i,run in enumerate(array(arm["runs"],2,2)):
            fields(run,"build checkpoint rows")
            require(token(run["build"]) not in builds)
            builds.add(run["build"])
            registration=registrations[i]
            artifact=registration["artifact"]
            config=dict(method=name,manifest=digest(plan["sources"].get(name,plan["parent"])),
                        config=artifact["config"],parent=plan["parent"],trial=digest(plan),build=run["build"])
            require(integer(artifact["seed"])==integer(plan["seed"]))
            require(verify_checkpoint(registration,root/str(i),config,run))
            bases=[f["sha256"] for f in artifact["files"] if f["kind"]=="BASE"]
            require(len(bases)==1)
            require(parent==bases[0])
            if i:
                for field in ("code","runtime","evaluator","config"):
                    require(artifact[field]==registrations[0]["artifact"][field])
            outputs.append(evaluate(run["rows"],cases))
        (metrics,passed),(repeat,reproduced)=outputs
        mismatch=len(passed ^ reproduced)
        metrics.update(rebuilt=repeat,mismatch=mismatch,initialNano=one_time,
                       totalOperatingNano=metrics["inferenceNano"]+integer(arm["overheadNano"]))
        reports[name]=metrics
        if name=="BASE":
            baseline=passed
            baseCost=min(metrics["inferenceNano"],repeat["inferenceNano"])+arm["overheadNano"]
            continue
        loss=max(len((baseline & retain)-p) for p in (passed,reproduced))
        saving=baseCost-max(metrics["inferenceNano"],repeat["inferenceNano"])-arm["overheadNano"]
        recovery=(one_time*len(blind)+saving-1)//saving if saving>0 else None
        safe=(recovery is not None and recovery<=integer(plan["usefulTasks"])
              and one_time<=integer(plan["capNano"]) and loss*10000<=integer(plan["forgettingBps"],0,10000)*len(retain)
              and mismatch*10000<=integer(plan["repeatBps"],0,10000)*len(cases)
              and all(len(p&blind)>=len(baseline&blind) for p in (passed,reproduced))
              and all(not any(c["criticalErrors"] for c in m["tasks"].values())
                      and m["p95Ms"]<=integer(plan["latencyMs"],1) for m in (metrics,repeat)))
        metrics.update(forgotten=loss,forgettingShare=ratio(loss,len(retain)),recoveryTasks=recovery,
                       decision="REVIEW" if safe else "HOLD")
    return dict(decision="REVIEW" if any(reports[a]["decision"]=="REVIEW" for a in ARMS[1:]) else "HOLD",
                arms=reports,trainingAllowed=False,loadAllowed=False)
