"""冻结窗口的全成本复算。推理和工时只能从原始核算传入，投入只作比率分母。"""
from collections import Counter
from decimal import Decimal, localcontext
from task_steps import ref
from task_pools import allocate_pools
from v9_evaluation import array, fields, integer, require

CATEGORIES = {"TOOLS", "INFRA", "KNOWLEDGE", "REWORK", "SYSTEM", "LOSS"}


def economics(source, tasks, total, seconds, solved, automatic, reopened, observed, complete, *, window=None, projected=None, portfolio=False):
    """按冻结任务集合配平原账，证据不全时只保留已核实的数字。"""
    pooled=source["schema"]=="task-economics/2"
    fields(source, "schema revision evidenceRef currency coverage lines laborNanoPerSecond investmentNano "
                   "cohort controls qualityRef qualityPassed"+(" pools" if pooled else ""))
    require((pooled or source["schema"] == "task-economics/1") and source["currency"] == "USD")
    ref(source["revision"])
    ref(source["evidenceRef"])
    reasons = set()
    covered = [ref(k) for k in array(source["coverage"],len(CATEGORIES),0)]
    require(len(set(covered)) == len(covered) and set(covered) <= CATEGORIES)
    if set(covered) != CATEGORIES:
        reasons.add("EXPENSE_GAP")
    entries, credits, amounts = {}, Counter(), Counter()
    for line in array(source["lines"],10000,0):
        fields(line,"id category nano reverses evidenceRef")
        key = ref(line["id"])
        ref(line["evidenceRef"])
        category = ref(line["category"])
        require(category in covered and key not in entries)
        n = integer(line["nano"],1)
        original = line["reverses"]
        if original is not None:
            parent = entries.get(ref(original))
            require(parent and parent["category"] == category and parent["reverses"] is None)
            credits[original] += n
            require(credits[original] <= parent["nano"])
            n = -n
        amounts[category] += n
        entries[key] = line

    if pooled:
        extra,bindings,pending=allocate_pools(source["pools"],window,tasks,covered,entries)
        amounts.update(extra)
        if pending:
            reasons.add("ALLOCATION_GAP")
        if projected is not None:
            for task,items in bindings.items():
                projected[task]["allocations"]=items

    weights, seen = Counter(), set()
    severe = critical = 0
    # 只有独立校验过逐窗任务和请求归属的汇总路径允许扩大队列。
    for task in array(source["cohort"],100000 if portfolio else 500):
        fields(task,"taskRef stratum severity evidenceRef")
        key = ref(task["taskRef"])
        ref(task["evidenceRef"])
        require(key in tasks and key not in seen)
        seen.add(key)
        weights[ref(task["stratum"])] += 1
        require(task["severity"] in ("NONE","SEVERE","CRITICAL","UNKNOWN"))
        if task["severity"]=="UNKNOWN":
            reasons.add("QUALITY_GAP")
        severe += task["severity"] in ("SEVERE","CRITICAL")
        critical += task["severity"]=="CRITICAL"
    require(seen==set(tasks))
    if critical:
        reasons.add("CRITICAL_ERROR")
    require(type(source["qualityPassed"]) is bool)
    if not source["qualityPassed"] or source["qualityRef"] is None:
        reasons.add("QUALITY_GAP")
    else:
        ref(source["qualityRef"])

    controls = {}
    for control in array(source["controls"],500,0):
        fields(control,"stratum nanoPerTask evidenceRef")
        name = ref(control["stratum"])
        require(name in weights and name not in controls)
        ref(control["evidenceRef"])
        controls[name] = integer(control["nanoPerTask"])
    if controls.keys()!=weights.keys():
        reasons.add("CONTROL_MISSING")
    investment = integer(source["investmentNano"])
    if not investment:
        reasons.add("INVESTMENT_GAP")
    rate = source["laborNanoPerSecond"]
    if rate is not None:
        integer(rate)
    elif seconds:
        reasons.add("LABOR_RATE_GAP")

    result = dict(netNano=None,actualNano=None,roi=None)
    with localcontext() as ctx:
        ctx.prec = 40
        def ratio(n,d):
            return str(Decimal(n)/d) if d else None
        details = dict(costPerResolutionUsd=None,baselineNano=None,severe=severe,
                       severePerThousand=None if "QUALITY_GAP" in reasons else ratio(1000*severe,len(seen)),
                       aiOnlyRate=ratio(automatic,len(seen)) if complete else None,
                       reopenRate=ratio(reopened,observed) if complete else None,
                       knownExpensesNano={k:str(amounts[k]) for k in sorted(covered)})
        if pooled:
            details.update(poolCount=len(source["pools"]),shareCount=sum(map(len,bindings.values())))
        if complete and not reasons.intersection({"EXPENSE_GAP","LABOR_RATE_GAP","ALLOCATION_GAP"}):
            actual = total + seconds*(rate or 0) + sum(amounts.values())
            require(actual < 10**38)
            result["actualNano"] = str(actual)
            details["costPerResolutionUsd"] = ratio(actual,solved*10**9)
            if not reasons - {"INVESTMENT_GAP"}:
                baseline = sum(controls[k]*v for k,v in weights.items())
                details["baselineNano"] = str(baseline)
                result.update(netNano=str(baseline-actual),roi=ratio(baseline-actual,investment))
    return dict(result,economics=details),reasons
