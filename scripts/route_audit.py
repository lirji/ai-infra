"""对齐分段入口、决策、计量和独立对照。模型调用与真实发布均不在复核权限内。"""
from collections import Counter
import math
import re

from inference_review import ratio, percentile
from v9_evaluation import array, digest, fields, integer, require, token

REASONS = "eligible fixed reserved missing expired pair mode policy unpriced context risk category".split()


def fingerprint(value):
    require(re.fullmatch("[0-9a-f]{64}", token(value)))
    return value


def observations(rows, names, segments):
    result = {}
    for row in array(rows, 20000, 0):
        fields(row, "segment request " + names)
        key = token(row["segment"]), token(row["request"])
        require(key[0] in segments and key not in result)
        result[key] = row
    return result


def replay(row):
    fields(row, "route calls input output nano")
    token(row["route"])
    for key in ("calls", "input", "output"):
        integer(row[key])
    if row["nano"] is not None:
        integer(row["nano"])
    return row


def paired_metrics(pairs, plan):
    """以题族为独立单元，对低风险同题正确率差给出保守双侧 Hoeffding 界。"""
    costs, solved, latency = Counter(), Counter(), {"strong": [], "economy": []}
    sizes = Counter()
    critical = diff = upper = 0
    refs = set()
    for row in pairs.values():
        require(row["risk"] in ("LOW", "CRITICAL"))
        family = token(row["family"])
        for arm in latency:
            obs = row[arm]
            fields(obs, "ref model correct cited refusalOK nano ms")
            require(token(obs["ref"]) not in refs and obs["model"] == plan[arm])
            refs.add(obs["ref"])
            require(all(type(obs[k]) is bool for k in ("correct", "cited", "refusalOK")))
            costs[arm] += integer(obs["nano"])
            latency[arm].append(integer(obs["ms"]))
            solved[arm] += int(obs["correct"] and obs["cited"] and obs["refusalOK"])
        upper += max(0, row["strong"]["nano"] - row["economy"]["nano"])
        if row["risk"] == "LOW":
            sizes[family] += 1
            diff += int(row["economy"]["correct"]) - int(row["strong"]["correct"])
        else:
            critical += int(any(not row[a][k] for a in latency for k in ("correct","cited","refusalOK")))
    n = sum(sizes.values())
    interval = None
    if n:
        radius = math.sqrt(2 * math.log(40) * sum(i*i for i in sizes.values())) / n
        interval = [max(-1, diff/n-radius), min(1, diff/n+radius)]
    p95 = {k:percentile(v,95) for k,v in latency.items()}
    # 缺关键题、无成功解答或分母为零时，不能宣称达到上线前指标。
    gates = dict(nonInferior=bool(interval and interval[0] >= -.01),
                 critical=len(pairs)>n and critical==0,
                 savings=bool(costs["strong"] and all(solved[k] for k in latency) and
                              costs["economy"]*solved["strong"]*10 <= costs["strong"]*solved["economy"]*9),
                 latency=bool(pairs and p95["economy"]*10 <= p95["strong"]*11))
    return dict(gates=gates, upperNano=str(upper), low=n, families=len(sizes), accuracyDelta=ratio(diff,n),
                interval95=interval, critical=len(pairs)-n, criticalErrors=critical,
                perSolvedNano={k:ratio(costs[k], solved[k]) for k in latency},
                p95Ms=p95)


def audit(data, grant, now):
    plan = grant["routePlan"]
    fields(plan, "project app strong economy policyRevision priceRevision artifact featureVersion start end expires seed segments")
    require(integer(plan["project"],1) == grant["project"] and integer(plan["featureVersion"]) == 1)
    require(integer(plan["start"]) < integer(plan["end"]) <= now < integer(plan["expires"]))
    require(grant["expires"] <= plan["expires"] and token(plan["strong"]) != token(plan["economy"]))
    for key in ("app", "policyRevision", "priceRevision", "seed"):
        token(plan[key])
    fingerprint(plan["artifact"])
    fields(data, "planDigest arrivals decisions meters pairs")
    require(data["planDigest"] == digest(plan))
    segments = plan["segments"]
    require(type(segments) is dict and 0 < len(segments) <= 20000)
    arrivals = observations(data["arrivals"], "at question early", segments)
    decisions = observations(data["decisions"], "reason additional suggestion off on", segments)
    meters = observations(data["meters"], "nano", segments)
    pairs = observations(data["pairs"], "question family risk strong economy", segments)
    require(pairs.keys() <= decisions.keys() <= arrivals.keys() and meters.keys() <= arrivals.keys())
    streams = dict(arrivals=arrivals, decisions=decisions, meters=meters, pairs=pairs)
    for name, stream in streams.items():
        counts = Counter(s for s,_ in stream)
        for segment, limits in segments.items():
            fields(limits, "arrivals decisions meters pairs")
            require(counts[token(segment)] == integer(limits[name], int(name=="arrivals")))
    first, additional, changed = Counter(), Counter(), Counter()
    # 重启分段使用各自的入口和计量分母，同一编号在其他段出现不能补齐本段缺口。
    coverage = {key:dict(first=Counter(),early=0,missingMeter=0,missingPrice=0,eligible=0,
                        total=row["arrivals"],observed=row["decisions"],metered=row["meters"],paired=row["pairs"])
                for key,row in segments.items()}
    billed = eligible_cost = unknown = early = 0
    for key, row in arrivals.items():
        require(plan["start"] <= integer(row["at"]) < plan["end"])
        fingerprint(row["question"])
        require(row["early"] is (key not in decisions))
        part = coverage[key[0]]
        cost = meters[key]["nano"] if key in meters else None
        if cost is None:
            unknown += 1
            part["missingPrice" if key in meters else "missingMeter"] += 1
        else:
            billed += integer(cost)
        if row["early"]:
            early += 1
            part["early"] += 1
            continue
        decision = decisions[key]
        reason = decision["reason"]
        more = array(decision["additional"], len(REASONS)-1, 0)
        require(reason in REASONS and len(set(more)) == len(more) and set(more) <= set(REASONS[1:])-{reason})
        first[reason] += 1
        part["first"][reason] += 1
        additional.update(more)
        off, on = replay(decision["off"]), replay(decision["on"])
        require(on["nano"] == cost)
        changed.update(k for k in off if off[k] != on[k])
        if reason == "eligible":
            require(not more and decision["suggestion"] in (plan["strong"],plan["economy"]))
            require(on["route"] in (plan["strong"],plan["economy"]))
            eligible_cost += cost or 0
            part["eligible"] += 1
        else:
            require(decision["suggestion"] is None and key not in pairs)
        if key in pairs:
            require(pairs[key]["question"] == row["question"])
    for part in coverage.values():
        require(sum(part["first"].values()) == part["observed"] == part["total"]-part["early"])
        part["first"]=dict(part["first"])
        part["unpaired"]=part["eligible"]-part["paired"]
    metrics = paired_metrics(pairs, plan)
    eligible = first["eligible"]
    return dict(decision="HOLD" if changed or unknown or not all(metrics["gates"].values()) else "REVIEW",
                segments=coverage, shadowOnly=True, total=len(arrivals), early=early, observed=len(decisions), metered=len(meters),
                unknown=unknown, knownNano=str(billed), eligibleNano=str(eligible_cost), eligible=eligible,
                first=dict(first), additional=dict(additional), share=ratio(eligible,len(arrivals)),
                pricedShare=ratio(eligible_cost,billed), paired=len(pairs), pairedShare=ratio(len(pairs),eligible),
                changed=dict(changed), comparison=metrics)
