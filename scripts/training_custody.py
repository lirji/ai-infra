"""逐阶段复查用途权利和制品血缘。核对加载清单，不加载模型。"""
from collections import defaultdict,deque
from quality_review import reviewers_for
from training_trial import ARMS,compare
from v9_evaluation import array,digest,fields,integer,require,token

STAGES="PLAN START READ CHECKPOINT EVALUATE REGISTER PRELOAD".split()


def dependencies(plan,registrations):
    """从试验原始登记求出每个分片集合的直接依赖，不能由加载方删减。"""
    graph=defaultdict(set)
    outputs=set()
    for method in ARMS:
        required={token(plan["parent"])}
        if method!="BASE":
            source=plan["sources"][method]
            if method=="DISTILL":
                required.add(token(source["teacher"]))
            for row in array(source["samples"],100000):
                required.add(token(row["source"]))
        for reg in array(registrations[method],2,2):
            artifact=digest(reg["artifact"])
            require(artifact not in outputs)
            outputs.add(artifact)
            for ref in required:
                graph[ref].add(artifact)
    require(not outputs.intersection(graph))
    return graph,outputs


def custody(data,current,directory,clock):
    grant=current()
    pin=digest(grant)
    plan=grant["trainingPlan"]
    audit=grant["custody"]
    fields(data,"trial stages")
    fields(audit,"app job producer reviewers snapshots loads derived trial")
    token(audit["app"])
    job=token(audit["job"])
    require(audit["trial"]==digest(plan) and grant["purpose"]==plan["purpose"])
    graph,artifacts=dependencies(plan,grant["registrations"])
    roots=set(graph)
    require(roots==plan["rights"].keys())
    families={token(r["family"]) for r in plan["cases"].values()}
    for source in plan["sources"].values():
        for row in source["samples"]:
            reviewer=token(audit["reviewers"][digest(row)])
            reviewers_for([reviewer,audit["producer"]])
            require(token(row["family"]) not in families and token(row["support"]))
    # 子制品和缓存按拓扑顺序登记。撤回任何祖先都冻结整条依赖链。
    known=set(artifacts)
    for row in array(audit["derived"],10000,0):
        fields(row,"id parents")
        key=token(row["id"])
        require(key not in known and key not in roots)
        for parent in array(row["parents"],32):
            require(parent in known)
            graph[parent].add(key)
        known.add(key)
    def hold(stage,bad):
        queue=deque(bad)
        frozen=set(bad)
        while queue:
            for child in graph.get(queue.popleft(),()):
                if child not in frozen:
                    queue.append(child)
                    frozen.add(child)
        return dict(decision="HOLD",stage=stage,blocked=sorted(known&frozen),trainingAllowed=False,loadAllowed=False)
    def check():
        if digest(current())!=pin:
            raise PermissionError()
        return integer(clock())
    last=0
    previous=dict.fromkeys(roots,0)
    receipts=set()
    fields(audit["snapshots"]," ".join(STAGES))
    for stage,row in zip(STAGES,array(data["stages"],7,7)):
        now=check()
        fields(row,"stage at watermark receipt")
        require(stage==row["stage"] and token(row["receipt"]) not in receipts)
        receipts.add(row["receipt"])
        last=integer(row["at"],last,now)
        snapshot=audit["snapshots"][stage]
        fields(snapshot,"binding watermark rights")
        require(snapshot["binding"]==digest([audit["app"],job,audit["trial"],row]))
        require(snapshot["rights"].keys()==snapshot["watermark"].keys()==roots)
        bad=set()
        for ref in roots:
            right=snapshot["rights"][ref]
            fields(right,"purpose expires revoked evidence revision")
            base=plan["rights"][ref]
            revision=integer(snapshot["watermark"][ref],1)
            if (right["revoked"] is not False or base["revoked"] is not False or
                token(right["purpose"])!=grant["purpose"] or token(right["evidence"])!=base["evidence"]
                or min(integer(right["expires"]),integer(base["expires"]))<=now
                or integer(right["revision"],1)!=revision or revision<previous[ref]):
                bad.add(ref)
            previous[ref]=revision
        if row["watermark"]!=digest(snapshot["watermark"]):
            return hold(stage,roots)
        if bad:
            return hold(stage,bad)
    # 比对候选加载顺序、运行依赖及评测绑定后，重新从磁盘核对全部实物和实测收益。
    require(audit["loads"].keys()==artifacts)
    for registrations in grant["registrations"].values():
        for reg in registrations:
            model=reg["artifact"]
            load=audit["loads"][digest(model)]
            fields(load,"job artifact evaluation runtime files approval")
            require(load["job"]==job and load["artifact"]==digest(model) and load["evaluation"]==reg["evaluationDigest"])
            require(load["runtime"]==model["runtime"] and load["files"]==model["files"] and token(load["approval"]))
    report=compare(data["trial"],grant,directory,check())
    now=check()
    expired={ref for ref in roots if min(plan["rights"][ref]["expires"],snapshot["rights"][ref]["expires"])<=now}
    if expired:
        return hold("PRELOAD",expired)
    return dict(report,stages=len(receipts),registration=digest(audit))
