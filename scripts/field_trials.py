"""真实环境的脱敏回执复核。只重算观测，不连接消费仓、业务库或部署节点。"""
from prompt_experiment import experiment
from route_audit import fingerprint
from v9_evaluation import array, digest, fields, integer, require, token


def unique(seen, ref):
    """同一份证明不能充当不同节点、不同重置或不同阶段的观测。"""
    require(token(ref) not in seen)
    seen.add(ref)


def report(failed, **metrics):
    return dict(decision="HOLD" if failed else "REVIEW", failed=failed, **metrics)


CLIENTS = ("java", "python", "typescript")
# 依次验证旧端接新网关、升级、网关回退和消费端降级。
VERSIONS = (("old", "new"), ("new", "new"), ("new", "old"), ("old", "old"))
VECTORS = ("CHAT", "STREAM", "INTERRUPTED", "LOST_RESPONSE", "REJECTED")


def sdk(data, plan):
    """比较三端同一规范请求。查单必须沿用原请求号或原业务键，送达与计费分开。"""
    fields(plan, "clients gateways vectors")
    fields(data, "clients")
    fields(plan["vectors"], " ".join(VECTORS))
    fields(plan["gateways"], "old new")
    fields(plan["clients"], " ".join(CLIENTS))
    fields(data["clients"], " ".join(CLIENTS))
    gateways = plan["gateways"]
    require(token(gateways["old"]) != token(gateways["new"]))
    receipts, operations, failed = set(), set(), []
    for lang, artifacts in plan["clients"].items():
        fields(artifacts, "old new commit")
        token(artifacts["commit"])
        require(fingerprint(artifacts["old"]) != fingerprint(artifacts["new"]))
        steps = array(data["clients"][lang], len(VERSIONS), len(VERSIONS))
        for i, (step, (client, server)) in enumerate(zip(steps, VERSIONS)):
            fields(step, "commit artifact gateway vectors")
            require(step["commit"] == artifacts["commit"] and step["artifact"] == artifacts[client]
                    and step["gateway"] == gateways[server])
            fields(step["vectors"], " ".join(VECTORS))
            for key, row in step["vectors"].items():
                fields(row, "receipt semanticDigest operation lookup posts inferences delivered")
                unique(receipts, row["receipt"])
                count = int(key != "REJECTED")
                operation = row["operation"]
                unique(operations, operation)
                lookup = operation if key in ("INTERRUPTED", "LOST_RESPONSE") else None
                if not (row["semanticDigest"] == fingerprint(plan["vectors"][key])
                        and integer(row["posts"]) == integer(row["inferences"]) == count
                        and row["lookup"] == lookup and row["delivered"] is (key in ("CHAT", "STREAM"))):
                    failed.append([lang, i, key])
    return report(failed, observations=len(receipts))


DENIED = ("CHANGED", "REVOKED", "OLD_TICKET", "LOST_LEASE", "NO_BUDGET")
AGENT_CASES = DENIED + ("READ", "WRITE", "DUPLICATE", "LOST_ACK", "RESUME", "CANCEL_RACE",
                        "TAKEOVER", "REPLAN_PENDING")


def agent(data, plan):
    """独立重置后核对订单、原号查单、答复和账本。并发取消以事前冻结的合法终态为准。"""
    fields(plan, "cases rounds")
    fields(data, "cases")
    rounds = integer(plan["rounds"], 3, 100)
    fields(plan["cases"], " ".join(AGENT_CASES))
    fields(data["cases"], " ".join(AGENT_CASES))
    resets, operations, receipts, failed = set(), set(), set(), []
    for key, expected in plan["cases"].items():
        fields(expected, "state writes nano")
        writes = integer(expected["writes"], 0, 1)
        nano = integer(expected["nano"])
        token(expected["state"])
        if key in DENIED or key == "READ":
            require(writes == 0)
        elif key not in ("CANCEL_RACE", "REPLAN_PENDING"):
            require(writes == 1)
        for i, row in enumerate(array(data["cases"][key], rounds, rounds)):
            fields(row, "reset operation receipt state reply writes extraDispatches lookup observedPending pending charges nano")
            unique(resets, row["reset"])
            unique(operations, row["operation"])
            unique(receipts, row["receipt"])
            lookup = row["lookup"]
            require(type(row["observedPending"]) is bool)
            must_lookup = key in ("LOST_ACK", "REPLAN_PENDING")
            recovered = row["observedPending"] and lookup == row["operation"]
            if not (row["state"] == row["reply"] == expected["state"] and integer(row["writes"]) == writes
                    and integer(row["extraDispatches"]) == integer(row["pending"]) == 0
                    and integer(row["nano"]) == nano and integer(row["charges"]) == int(nano > 0)
                    and (recovered if must_lookup or row["observedPending"] else lookup in (None, row["operation"]))):
                failed.append([key, i])
    return report(failed, resets=len(resets), rounds=rounds)


def rollback(data, plan):
    """仅核对隔离双节点的失败注入和旧版重读。草稿及生产发布始终保持停用。"""
    fields(plan, "templatePlan nodes approval")
    fields(data, "experiment nodes")
    token(plan["approval"])
    trial = experiment(data["experiment"], plan["templatePlan"])
    nodes = {token(x) for x in array(plan["nodes"], 2, 2)}
    require(len(nodes) == 2 and data["nodes"].keys() == nodes)
    receipts, failed = set(), []
    for name, row in data["nodes"].items():
        fields(row, "before candidate approval events unapproved production")
        last = 0
        correct = True
        for stage, event in zip(("FAILURE", "RESTORED", "REREAD"), array(row["events"], 3, 3)):
            fields(event, "stage at version receipt")
            unique(receipts, event["receipt"])
            last = integer(event["at"], last)
            require(stage == event["stage"])
            correct &= event["version"] == (trial["selected"] if stage == "FAILURE" else trial["parent"])
        if not (correct and trial["selected"] and row["candidate"] == trial["selected"] and row["approval"] == plan["approval"]
                and row["before"] == trial["parent"] and integer(row["unapproved"]) == integer(row["production"]) == 0):
            failed.append(name)
    return report(failed, selected=trial["selected"], publishAllowed=False)


def devices(data, plan):
    """在引擎对比前单独复核功率窗。没有完整设备清单和到达序列不计算成本。"""
    from engine_trial import energy, validate_devices
    fields(plan, "devices maxSkewUs maxGapUs electricityNanoPerKwh fixedNanoPerHour arrivals startUs endUs")
    fields(data, "points arrivals")
    validate_devices(plan)
    start = integer(plan["startUs"])
    end = integer(plan["endUs"], start + 1)
    last = 0
    for row in array(plan["arrivals"], 100000):
        fields(row, "tenant question pool atUs")
        token(row["tenant"])
        token(row["question"])
        require(row["pool"] in ("INTERACTIVE", "BATCH"))
        last = integer(row["atUs"], last, end - start - 1)
    require(digest(data["arrivals"]) == digest(plan["arrivals"]))
    meter = energy(plan, data["points"], start, end)
    return dict(decision="REVIEW", samples=len(data["points"]), arrivals=len(plan["arrivals"]), **meter)


def withdrawal(data, plan):
    """用撤回前冻结的登记和费用复算，撤回后只查回执，不再打开受限权重或训练样本。"""
    from quality_review import reviewers_for
    fields(plan, "revision executor reviewer root derived costs")
    fields(data, "revision probes")
    reviewers_for([plan["executor"], plan["reviewer"]])
    require(integer(data["revision"], 1) == integer(plan["revision"], 1))
    # 按拓扑次序恢复受影响的清单，来源、候选和缓存都由保管侧登记。
    affected = {token(plan["root"])}
    kinds = set()
    for row in array(plan["derived"], 10000):
        fields(row, "kind id parent")
        require(token(row["parent"]) in affected and row["kind"] in ("ARTIFACT", "ADAPTER", "CANDIDATE", "CACHE"))
        kinds.add(row["kind"])
        unique(affected, row["id"])
    require({"ARTIFACT", "CACHE"} <= kinds and data["probes"].keys() == affected - {plan["root"]})
    receipts, failed = set(), []
    for ref, probe in data["probes"].items():
        fields(probe, "before after cacheHits resident receipt")
        unique(receipts, probe["receipt"])
        if not (probe["before"] == "AVAILABLE" and probe["after"] == "DENIED"
                and integer(probe["cacheHits"]) == integer(probe["resident"]) == 0):
            failed.append(ref)
    costs = plan["costs"]
    fields(costs, "baseNano candidateNano tasks initialNano overheadNano usefulTasks")
    saving = integer(costs["baseNano"]) - integer(costs["candidateNano"]) - integer(costs["overheadNano"])
    initial = integer(costs["initialNano"]) * integer(costs["tasks"], 1)
    recovery = (initial + saving - 1) // saving if saving > 0 else None
    limit = integer(costs["usefulTasks"])
    within = recovery is not None and recovery <= limit
    if not within:
        failed.append("COST_RECOVERY")
    return report(failed, netSavingNano=str(saving), recoveryTasks=recovery,
                  withinLifetime=within, loadAllowed=False)


def restore(data, plan):
    """单程沿用异地核对规则，拒绝以回迁成功掩盖首次恢复时的损失。"""
    from v9_offsite_check import verify
    fields(plan, "outbound maxCapacityMs")
    result = verify(plan["outbound"], data)
    limit = integer(plan["maxCapacityMs"], 1)
    ok = result["passed"] and not result["missing"] and result["fullCapacityMs"] <= limit
    return dict(result, decision="REVIEW" if ok else "HOLD", cutoverAllowed=False)


def shadow(data, plan):
    """冻结两个节点各自的请求集合。制品和分段独立核对，不能用一台的观测补另一台。"""
    from route_audit import replay
    fields(plan, "artifact nodes")
    fields(data, "nodes")
    nodes = plan["nodes"]
    require(type(nodes) is dict and len(nodes) == 2 and data["nodes"].keys() == nodes.keys())
    receipts, failed = set(), []
    for node, requests in nodes.items():
        token(node)
        require(type(requests) is dict and 0 < len(requests) <= 20000)
        observations = data["nodes"][node]
        fields(observations, "artifact requests")
        require(observations["requests"].keys() == requests.keys())
        if observations["artifact"] != fingerprint(plan["artifact"]):
            failed.append([node, "ARTIFACT"])
        calls = 0
        for key, row in observations["requests"].items():
            fields(row, "question off on offReceipt onReceipt")
            unique(receipts, row["offReceipt"])
            unique(receipts, row["onReceipt"])
            require(row["question"] == fingerprint(requests[token(key)]))
            a, b = replay(row["off"]), replay(row["on"])
            calls += a["calls"]
            if a["nano"] is None or a != b:
                failed.append([node, key])
        if not calls:
            failed.append([node, "NO_TRAFFIC"])
    return report(failed, pairs=len(receipts)//2, shadowOnly=True)


def page_rebuild(data, plan):
    """把撤权与重建探针绑定到同一页图对照，重新建索引后也不能命中旧页或缓存。"""
    from evidence_search import page_trial
    fields(plan, "pageTrial revoked")
    fields(data, "trial probes")
    trial = page_trial(data["trial"], plan["pageTrial"])
    cases = plan["pageTrial"]["cases"]
    keys = array(plan["revoked"], 10000)
    require(len(set(keys)) == len(keys) and data["probes"].keys() == set(keys))
    receipts, failed = set(), []
    for key in keys:
        case = cases[token(key)]
        view = case["plan"]["view"]
        require(token(case["page"]) in case["plan"]["visible"])
        previous = view["generation"]
        revision = view["authRevision"] + 1
        for stage, row in zip(("REVOKED", "REBUILT"), array(data["probes"][key], 2, 2)):
            fields(row, "stage page generation authRevision hits bytes cacheHits neighbor receipt")
            unique(receipts, row["receipt"])
            require(row["stage"] == stage and row["page"] == case["page"])
            previous = integer(row["generation"], previous + int(stage == "REBUILT"))
            revision = integer(row["authRevision"], revision)
            if not (integer(row["hits"]) == integer(row["cacheHits"]) == integer(row["bytes"]) == 0
                    and row["neighbor"] is True):
                failed.append([key, stage])
    if trial["decision"] != "REVIEW":
        failed.append("TRIAL")
    return report(failed, trial=trial, probes=len(receipts))


TRIALS = {
    "shadow-pair/1": shadow,
    "page-rebuild/1": page_rebuild,
    "sdk-upgrade/1": sdk,
    "agent-reset/1": agent,
    "prompt-rollback/1": rollback,
    "device-window/1": devices,
    "model-withdrawal/1": withdrawal,
    "site-restore/1": restore,
}
