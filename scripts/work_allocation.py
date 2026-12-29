"""核验人时服务按窗口签出的工时修订与分片。仅使用脱敏引用，不处理工资。"""
from collections import defaultdict
from task_steps import ref
from v9_evaluation import array,fields,integer,require


def allocate(source,tasks,cutoff):
    """按修订还原有效工时，逐人逐区间守恒。缺分配依据时隔离整个受影响任务。"""
    require(source["schema"]=="work-log/2")
    by_work=defaultdict(dict)
    for row in array(source["rows"],10000,0):
        fields(row,"workRef workerRef revision recordedAt at seconds taskRef activity voided evidenceRef")
        key=ref(row["workRef"])
        version=integer(row["revision"],1)
        ref(row["evidenceRef"])
        ref(row["workerRef"])
        require(type(row["voided"]) is bool and row["activity"] in ("PROCESS","ANSWER","REWORK","QA","BREAK"))
        start=integer(row["at"],tasks[ref(row["taskRef"])],cutoff)
        end=start+integer(row["seconds"],1)
        integer(row["recordedAt"],end,cutoff)
        require(by_work[key].setdefault(version,row)==row)
    events=defaultdict(lambda:defaultdict(list))
    latest={}
    human=set()
    for key,history in by_work.items():
        previous=None
        for index,version in enumerate(sorted(history),1):
            row=history[version]
            require(version==index)
            if previous:
                require(previous["workerRef"]==row["workerRef"] and not previous["voided"]
                        and previous["recordedAt"]<=row["recordedAt"])
            else:
                require(not row["voided"])
            previous=row
        if row["voided"]:
            continue
        latest[key]=row
        if row["activity"] not in ("QA","BREAK"):
            human.add(row["taskRef"])
        worker=events[row["workerRef"]]
        worker[row["at"]].append((key,True))
        worker[row["at"]+row["seconds"]].append((key,False))
    proofs={}
    for proof in array(source["allocations"],20000,0):
        fields(proof,"workerRef start end ruleRevision evidenceRef shares")
        ref(proof["evidenceRef"])
        ref(proof["ruleRevision"])
        key=ref(proof["workerRef"]),integer(proof["start"]),integer(proof["end"])
        require(key not in proofs)
        proofs[key]=proof
    unknown=set()
    totals=defaultdict(int)
    for worker,points in events.items():
        active=set()
        breaks=set()
        times=sorted(points)
        for start,end in zip(times,times[1:]):
            for work,enter in points[start]:
                target=breaks if latest[work]["activity"]=="BREAK" else active
                (target.add if enter else target.remove)(work)
            if not active or breaks:
                continue
            if len(active)==1:
                shares={next(iter(active)):end-start}
            else:
                proof=proofs.pop((worker,start,end),None)
                if proof is None:
                    unknown.update(latest[k]["taskRef"] for k in active)
                    continue
                shares={}
                for entry in array(proof["shares"],10000):
                    fields(entry,"workRef revision seconds")
                    key=ref(entry["workRef"])
                    require(key in active and key not in shares and integer(entry["revision"],1)==latest[key]["revision"])
                    shares[key]=integer(entry["seconds"],0,end-start)
                require(shares.keys()==active and sum(shares.values())==end-start)
            for key,seconds in shares.items():
                row=latest[key]
                totals[row["taskRef"],row["activity"]]+=seconds
    require(not proofs)
    return human,unknown,None if unknown else dict(totals)
