"""由评测保管人在隔离域封题、复核选票。运行包只含别名及问题引用。"""
from collections import defaultdict
from quality_review import reviewers_for
from v9_evaluation import array, digest, fields, integer, require, token


def seal(samples, policy):
    """对运行方仅返回别名与问题引用。"""
    return partition(samples,policy)[0]


def partition(samples, policy):
    """将共享来源、订单、谱系、改写或问题的题目传递合并，拒绝跨集合和跨时间泄漏。"""
    fields(policy,"revision blindAfter maxFamily retired")
    revision=token(policy["revision"])
    cutoff=integer(policy["blindAfter"],1)
    limit=integer(policy["maxFamily"],1,10000)
    retired={token(ref) for ref in array(policy["retired"],100000,0)}
    owners, parents, members = {}, {}, defaultdict(list)

    def root(key):
        while parents[key]!=key:
            parents[key]=parents[parents[key]]
            key=parents[key]
        return key

    for s in array(samples,10000):
        fields(s,"id questionRef answerRef split at origin links")
        key=token(s["id"])
        require(key not in parents)
        parents[key]=key
        require(s["split"] in ("DEV","CALIBRATION","BLIND"))
        require(s["origin"] in ("REAL","GENERATED","KNOWN_FAILURE"))
        require(s["origin"]=="REAL" or s["split"]=="DEV")
        require((integer(s["at"])>=cutoff)==(s["split"]=="BLIND"))
        question=token(s["questionRef"])
        require(question!=token(s["answerRef"]))
        # 所有来源引用共用同一命名空间，封存后按成员引用退役，不能换一版题号再用。
        for ref in [question]+[token(v) for v in array(s["links"],32)]:
            require(s["split"]!="BLIND" or ref not in retired)
            parents[root(key)]=root(owners.setdefault(ref,key))
    for s in samples:
        members[root(s["id"])].append(s)
    bundle=[]
    membership={}
    answers={s["answerRef"] for s in samples}
    for group in members.values():
        require(len(group)<=limit and len({s["split"] for s in group})==1)
        family=digest(sorted(s["id"] for s in group))
        for s in group:
            require(s["questionRef"] not in answers)
            alias=digest([revision,family,s["id"]])
            membership[alias]=(family,s["split"],s["id"])
            if s["split"]=="BLIND":
                bundle.append(dict(alias=alias,questionRef=s["questionRef"]))
    require(bundle)
    bundle.sort(key=lambda row:row["alias"])
    return dict(seal=digest([policy,sorted(samples,key=lambda s:s["id"])]),run=bundle,families=len(members)),membership


def adjudicate(ballots, registry):
    """按独立登记的自然人和提交顺序核对匿名结果，整包未决时禁止输出部分标签。"""
    fields(registry,"seal assignments people excluded")
    seal_id=token(registry["seal"])
    people=registry["people"]
    excluded=[token(people[token(account)]) for account in array(registry["excluded"],1000)]
    groups=defaultdict(list)
    seen=set()
    for b in array(ballots,60000,0):
        fields(b,"seal resultRef receipt actor stage label")
        require(b["seal"]==seal_id and token(b["receipt"]) not in seen)
        seen.add(b["receipt"])
        require(b["stage"] in ("REVIEW","RESOLVE"))
        require(b["label"] in ("PASS","FAIL","LEAK"))
        groups[token(b["resultRef"])].append(b)
    labels={}
    pending=0
    for assignment in array(registry["assignments"],20000):
        fields(assignment,"resultRef reviewers resolver")
        key=token(assignment["resultRef"])
        require(key not in labels)
        labels[key]=None
        accounts=array(assignment["reviewers"],2,2)+[assignment["resolver"]]
        reviewers_for([people[token(a)] for a in accounts],excluded)
        votes={}
        for b in groups.pop(key,[]):
            actor=token(b["actor"])
            require(actor not in votes)
            if b["stage"]=="REVIEW":
                require(actor in accounts[:2])
            else:
                require(actor==accounts[2] and len(set(votes.values()))==2)
            votes[actor]=b["label"]
        if len(votes)==3:
            labels[key]=votes[accounts[2]]
        elif len(votes)==2 and len(set(votes.values()))==1:
            labels[key]=votes[accounts[0]]
        else:
            pending+=1
    require(not groups)
    if pending:
        return dict(decision="HOLD",pending=pending)
    return dict(decision="HOLD" if any(b["label"]=="LEAK" for b in ballots) else "REVIEW",pending=0,
                labels=labels,receiptDigest=digest([seal_id,ballots]))
