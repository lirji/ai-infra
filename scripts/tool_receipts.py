"""独立核对 Agent 工具回执及领域副作用。只读文件，UNKNOWN 不触发重试。"""
import argparse
from collections import Counter
from pathlib import Path
import re

from v9_evaluation import array, canonical, fields, integer, read, require, token

EVENT = ("schema source eventId operationRef sequence taskRef tool version effectClass state "
         "resultRef durationUs traceRef bindingDigest authRevision confirmationRef")
FINAL = {"SUCCEEDED", "FAILED", "DENIED"}


def audit(manifest, events, domain):
    fields(manifest,"schema tools operations")
    require(manifest["schema"]=="tool-manifest/1")
    tools = {}
    for spec in array(manifest["tools"],100):
        fields(spec,"tool version source effectClass queryable")
        key = token(spec["tool"]), token(spec["version"])
        require(key not in tools and spec["effectClass"] in ("READ","WRITE"))
        require(spec["effectClass"]=="READ" or spec["queryable"] is True)
        tools[key]=spec
    states,bindings,seen,tickets,intents = {},{},{},{},set()
    for op in array(manifest["operations"],500):
        fields(op,"operationRef taskRef tool version bindingDigest authRevision")
        ref = token(op["operationRef"])
        require(re.fullmatch("[a-f0-9]{64}",op["bindingDigest"]))
        intent = token(op["taskRef"]),op["bindingDigest"]
        require(ref not in bindings and intent not in intents and (op["tool"],op["version"]) in tools)
        intents.add(intent)
        bindings[ref]=op
        states[ref]=(0,None,None,None)
    for event in array(events,5000,0):
        fields(event,EVENT)
        require(event["schema"]=="tool-observation/1")
        key=token(event["source"]),token(event["eventId"])
        if key in seen:
            require(seen[key]==canonical(event))
            continue
        seen[key]=canonical(event)
        ref=event["operationRef"]
        op=bindings[ref]
        require(all(event[k]==op[k] for k in op))
        spec=tools[op["tool"],op["version"]]
        require(event["source"]==spec["source"] and event["effectClass"]==spec["effectClass"])
        seq,previous,ticket,_=states[ref]
        state=event["state"]
        require(integer(event["sequence"])==seq+1)
        token(event["traceRef"])
        integer(event["durationUs"])
        integer(event["authRevision"],1)
        next_states={
            None:{"PROPOSED"},
            "PROPOSED":{"DENIED","CONFIRMED" if spec["effectClass"]=="WRITE" else "DISPATCHED"},
            "CONFIRMED":{"DISPATCHED","DENIED"},
            "DISPATCHED":{"SUCCEEDED","FAILED","UNKNOWN"},
            "UNKNOWN":{"SUCCEEDED","FAILED"},
        }
        require(state in next_states.get(previous,set()))
        if state=="CONFIRMED":
            ticket=token(event["confirmationRef"])
            require(ticket not in tickets)
            tickets[ticket]=ref
        require(event["confirmationRef"]==ticket)
        if state in ("SUCCEEDED","FAILED"):
            token(event["resultRef"])
        else:
            require(event["resultRef"] is None)
        states[ref]=(seq+1,state,ticket,event["resultRef"])

    checked=set()
    writes=0
    for receipt in array(domain,500,0):
        fields(receipt,"operationRef bindingDigest resultRef state writes")
        ref=receipt["operationRef"]
        require(ref not in checked and bindings[ref]["bindingDigest"]==receipt["bindingDigest"])
        checked.add(ref)
        op=bindings[ref]
        _,state,_,result=states[ref]
        require(state in FINAL and state==receipt["state"] and result==receipt["resultRef"])
        expected=state=="SUCCEEDED" and tools[op["tool"],op["version"]]["effectClass"]=="WRITE"
        require(integer(receipt["writes"])==int(expected))
        writes+=int(expected)
    counts=Counter(state or "MISSING" for _,state,_,_ in states.values())
    pending=sum(n for k,n in counts.items() if k not in FINAL)
    return dict(schema="tool-audit/1",states=dict(counts),writes=writes,unknown=counts["UNKNOWN"],
                pending=pending,unverified=len(states)-len(checked),events=len(seen),
                decision="REVIEW" if not pending and len(checked)==len(states) else "HOLD")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("manifest","events","domain"):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    try:
        result=audit(*(read(path) for path in (args.manifest,args.events,args.domain)))
    except (ValueError,TypeError,OSError,KeyError,RecursionError):
        result=dict(decision="HOLD",reason="INVALID_TOOL_EVIDENCE")
    print(canonical(result))
    raise SystemExit(int(result["decision"]=="HOLD"))
