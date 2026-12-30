"""核对已冻结计划与独立预算快照。仅提出待复核节点，永不执行工具或释放预留。"""
from tool_receipts import audit
from v9_evaluation import array, digest, fields, integer, require, token


def inspect(plan, checkpoint, manifest, events, domain, now):
    fields(plan, "runRef taskRef planRevision deadline maxSteps maxReplans budgetRef nodes")
    fields(checkpoint, "runRef taskRef planDigest planRevision authRevision budgetRef remainingNano leaseEpoch currentEpoch "
                       "leaseUntil initialRef approved replans spentNano reservedNano capNano")
    for key in ("taskRef", "runRef", "budgetRef"):
        require(token(checkpoint[key]) == plan[key])
    require(integer(checkpoint["planRevision"], 1) == integer(plan["planRevision"], 1))
    require(checkpoint["planDigest"] == digest(plan))
    require(integer(checkpoint["leaseEpoch"], 1) == integer(checkpoint["currentEpoch"], 1))
    require(integer(now) < min(integer(plan["deadline"]), integer(checkpoint["leaseUntil"])))
    require(integer(checkpoint["replans"]) <= integer(plan["maxReplans"], 0, 1))
    used = integer(checkpoint["spentNano"]) + integer(checkpoint["reservedNano"])
    remaining = min(integer(checkpoint["remainingNano"]), integer(checkpoint["capNano"]) - used)
    require(remaining >= 0)
    nodes = {}
    operations = {o["operationRef"]: o for o in manifest["operations"]}
    for node in array(plan["nodes"], integer(plan["maxSteps"], 1, 12)):
        fields(node, "id requires tool version effectClass inputRef outputSchema limit")
        key = token(node["id"])
        deps = array(node["requires"], 11, 0)
        require(key not in nodes and len(set(deps)) == len(deps))
        require(node["inputRef"] in deps if deps else node["inputRef"] == checkpoint["initialRef"])
        op = operations[key]
        require(op["taskRef"] == plan["taskRef"] and integer(op["authRevision"], 1) == integer(checkpoint["authRevision"], 1))
        allowed = checkpoint["approved"][key]
        require(allowed["bindingDigest"] == op["bindingDigest"])
        require(all(node[k] == allowed[k] for k in ("tool", "version", "effectClass", "outputSchema")))
        require(all(op[k] == node[k] for k in ("tool", "version")))
        require(any(all(spec[k] == node[k] for k in ("tool","version","effectClass")) for spec in manifest["tools"]))
        require(integer(node["limit"]) <= integer(allowed["limit"]))
        nodes[key] = node
    require(nodes.keys() == operations.keys())
    for node in nodes.values():
        require(set(node["requires"]) <= nodes.keys())
        if node["requires"]:
            require(nodes[node["inputRef"]]["outputSchema"] == checkpoint["approved"][node["id"]]["inputSchema"])
    ordered = []
    while len(ordered) < len(nodes):
        next_keys = sorted(k for k in nodes.keys() - set(ordered) if set(nodes[k]["requires"]) <= set(ordered))
        require(next_keys)
        ordered.extend(next_keys)
    report = audit(manifest, events, domain)
    verified = {d["operationRef"] for d in domain if d["state"] == "SUCCEEDED"}
    state = {}
    for event in events:
        key = event["operationRef"]
        if event["sequence"] <= state.get(key, (0, None))[0]:
            continue
        require(all(state.get(dep, (0, None))[1] == "SUCCEEDED" and dep in verified for dep in nodes[key]["requires"]))
        state[key] = event["sequence"], event["state"]
    unresolved = sorted(k for k, (_, v) in state.items() if v in ("UNKNOWN", "DISPATCHED")
                        or (v in ("SUCCEEDED", "FAILED") and k not in {d["operationRef"] for d in domain}))
    ready = []
    # 不同操作号反复指向同一终态回执不能证明进展，未知操作仍须优先查单。
    results=[d["resultRef"] for d in domain if d["state"]=="SUCCEEDED"]
    if unresolved:
        action = "LOOKUP_ONLY"
    elif len(set(results))!=len(results) or any(v in ("FAILED","DENIED") for _, v in state.values()):
        action = "WAIT_HUMAN"
    elif sum(node["limit"] for k, node in nodes.items() if k not in verified) > remaining:
        action = "BUDGET_HOLD"
    elif verified == nodes.keys():
        action = "COMPLETE"
    else:
        action = "REVIEW"
        for key in ordered:
            if key not in verified and set(nodes[key]["requires"]) <= verified:
                if nodes[key]["effectClass"] == "WRITE":
                    if not ready:
                        ready.append(key)
                    break
                ready.append(key)
                if len(ready) == 2:
                    break
    return dict(action=action, review=ready, lookup=unresolved, remainingNano=remaining, receiptAudit=report)
