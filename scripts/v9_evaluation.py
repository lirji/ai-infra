"""R6/R7 脱敏离线复算，输入为冻结清单及单独导出的观察文件。示例见 tests/v9_evaluation.py。"""

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from retrieval_evidence import evaluate_generations

SIDES = ("active", "candidate")
METRICS = ("documentRecall3", "documentMrr", "evidenceRecall3", "evidenceMrr")
EXPECTATIONS = {"ANSWER", "NO_ANSWER", "DENY"}
FACTS = {"amount", "unit", "negation", "exception"}
MAX_BYTES = 32 * 1024 * 1024


def require(condition):
    if not condition:
        raise ValueError("数据范围、类型或观察结果不符合清单")


def fields(row, names):
    require(type(row) is dict and set(row) == set(names.split()))


def integer(value, low=0, high=2**63 - 1):
    require(type(value) is int and low <= value <= high)
    return value


def token(value):
    require(
        type(value) is str and 0 < len(value.encode()) <= 256 and value == value.strip() and value.isprintable()
    )
    return value


def array(value, maximum, minimum=1):
    require(type(value) is list and minimum <= len(value) <= maximum)
    return value


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def digest(value):
    return sha256(canonical(value).encode()).hexdigest()


def ratio(n, d):
    return n / d if d else None


def identity(row):
    return (token(row["partition"]), token(row["doc"]), integer(row["version"], 1), token(row["revision"]))


def pair(plan, observations, kind):
    fields(observations, "manifest rows")
    require(plan["schema"] == "v9-" + kind + "/1" and digest(plan) == observations["manifest"])
    return observations["rows"]


def validate_case(case, sides, splits):
    fields(
        case,
        "caseId family split risk sources annotationRevision queryRef actorRef accessRevision "
        "expectation mode partitions scope sequence views gold facts reviewers",
    )
    for k in ("caseId", "annotationRevision", "actorRef", "queryRef", "accessRevision"):
        token(case[k])
    require(case["expectation"] in EXPECTATIONS and case["split"] in ("DEV", "BLIND"))
    require(case["risk"] in ("STANDARD", "CRITICAL"))
    reviews = array(case["reviewers"], 3, 2 if case["risk"] == "CRITICAL" else 1)
    require(len(set(map(token, reviews))) == len(reviews))
    # 同一模板族、原件或问题不能同时进入调试与盲测。关联字段绝不进入输出。
    keys = [("family", token(case["family"])), ("query", case["queryRef"])]
    for source in array(case["sources"], 128):
        fields(source, "sourceRef sourceDigest")
        require(re.fullmatch("[0-9a-f]{64}", source["sourceDigest"]))
        keys.extend([("source", token(source["sourceRef"])), ("digest", source["sourceDigest"])])
    for key in keys:
        require(splits.setdefault(key, case["split"]) == case["split"])
    partitions = array(case["partitions"], 32)
    require(len(set(map(token, partitions))) == len(partitions))
    require(
        (case["mode"] == "private" and len(partitions) == 1 and "public" not in partitions)
        or (case["mode"] == "mixed" and len(partitions) > 1 and "public" in partitions)
    )
    scope = array(case["scope"], 1000, 0)
    require(len(set(map(identity, scope))) == len(scope))
    for doc in scope:
        fields(doc, "partition doc revision version artifacts")
        fields(doc["artifacts"], "active candidate")
        require(doc["partition"] in partitions and len(set(map(token, doc["artifacts"].values()))) == 2)
    integer(case["sequence"])
    fields(case["views"], "active candidate")
    fields(sides, "active candidate")
    for side in SIDES:
        view = case["views"][side]
        fields(view, "generation epoch profile")
        token(view["generation"])
        token(view["profile"])
        integer(view["epoch"], 1)
        result = sides[side]
        fields(
            result, "status partial actor queryRef sequence view hits accessRevision outcome citations facts"
        )
        require(result["status"] == "OK" and result["partial"] is False)
        require(result["actor"] == case["actorRef"] and canonical(result["view"]) == canonical(view))
        require(integer(result["sequence"]) == case["sequence"])
        require(all(result[k] == case[k] for k in ("queryRef", "accessRevision")))
        require(result["outcome"] in EXPECTATIONS)
        for hit in array(result["hits"], 3, 0):
            fields(hit, "partition doc version revision generation shared artifact groups")
            for group in array(hit["groups"], 1024):
                array(group, 1024)
                require(len(set(map(canonical, group))) == len(group))
        array(result["citations"], 1024, 0)
        if result["outcome"] != "ANSWER":
            require(not result["citations"] and not result["facts"] and not result["hits"])
        if case["expectation"] != "ANSWER":
            require(not result["hits"] and not result["citations"] and not result["facts"])
    require(case["views"]["active"]["generation"] != case["views"]["candidate"]["generation"])
    for facts in [case["facts"], *(sides[s]["facts"] for s in SIDES)]:
        require(type(facts) is dict and facts.keys() <= FACTS)
        for value in facts.values():
            require(re.fullmatch("[0-9a-f]{64}", value))
    if case["expectation"] != "ANSWER":
        require(case["gold"] == [] and case["facts"] == {})
        return {}
    # 将每个必需证据组作为独立标注交给原评分器，排名取所有必需组中最晚命中的一组。
    base = dict(case, id=case["caseId"], actor=case["actorRef"])
    metrics = []
    for gold in array(case["gold"], 32):
        fields(gold, "partition doc version revision ranges")
        array(gold["ranges"], 1024)
        metrics.append(evaluate_generations([dict(base, gold=gold)], {case["caseId"]: sides}))
    require(len(set(map(canonical, case["gold"]))) == len(metrics))
    return {s: {k: min(r[s][k] for r in metrics) for k in METRICS} for s in SIDES}


def cited(case, result):
    """引用用从一开始的命中、组、片段序号表示。要求每组完整，不把两组拆散的例外拼在一起。"""
    required = [(identity(g), set(map(canonical, g["ranges"]))) for g in case["gold"]]
    selected = defaultdict(set)
    for item in result["citations"]:
        h, g, p = array(item, 3, 3)
        hit = result["hits"][integer(h, 1, len(result["hits"])) - 1]
        group = hit["groups"][integer(g, 1, len(hit["groups"])) - 1]
        value = canonical(group[integer(p, 1, len(group)) - 1])
        selected[identity(hit), h, g].add(value)
    good = set()
    covered = 0
    for doc, expected in required:
        for key, actual in selected.items():
            if key[0] == doc and expected <= actual:
                good.update((key, value) for value in expected)
                covered += 1
                break
    return covered, len(good)


def quality(plan, observations):
    fields(plan, "schema cases")
    rows = pair(plan, observations, "quality")
    cases = array(plan["cases"], 1000)
    require(type(rows) is dict and len(cases) == len(rows) == len({c["caseId"] for c in cases}))
    require(rows.keys() == {c["caseId"] for c in cases})
    totals = defaultdict(Counter)
    splits, failures, regressions = {}, [], []
    for number, case in enumerate(cases, 1):
        sides = rows[case["caseId"]]
        scores = validate_case(case, sides, splits)
        regression = any(scores["candidate"][k] < scores["active"][k] for k in METRICS) if scores else False
        if regression:
            regressions.append(number)
        for side, result in sides.items():
            covered, correct = cited(case, result)
            wrong = [k for k in FACTS if case["facts"].get(k) != result["facts"].get(k)]
            failed = (
                case["expectation"] != result["outcome"]
                or bool(wrong)
                or covered != len(case["gold"])
                or correct != len(result["citations"])
                or (case["risk"] == "CRITICAL" and side == "candidate" and regression)
            )
            if failed and side == "candidate":
                failures.append(number)
            stats = totals[case["split"], case["risk"], side]
            stats.update(
                inputs=1,
                failed=int(failed),
                groups=len(case["gold"]),
                covered=covered,
                cited=len(result["citations"]),
                correct=correct,
            )
            stats[case["expectation"]] += 1
            stats.update(wrong)
            if scores:
                stats.update(scores[side])
    summaries = []
    for (split, risk, side), stats in sorted(totals.items()):
        summaries.append(
            dict(
                split=split,
                risk=risk,
                side=side,
                inputs=stats["inputs"],
                expected={k: stats[k] for k in sorted(EXPECTATIONS)},
                failed=stats["failed"],
                factErrors={k: stats[k] for k in sorted(FACTS)},
                citationPrecision=ratio(stats["correct"], stats["cited"]),
                requiredCoverage=ratio(stats["covered"], stats["groups"]),
                **{k: ratio(stats[k], stats["ANSWER"]) for k in METRICS},
            )
        )
    missing = sorted(EXPECTATIONS - {c["expectation"] for c in cases if c["split"] == "BLIND"})
    return {
        "candidateFailures": failures,
        "regressions": regressions,
        "missingBlindGroups": missing,
        "passed": not failures and not missing,
        "strata": summaries,
        "productionDecision": "HOLD",
    }


def distribution(values):
    samples = sorted(values)
    return {
        "p" + str(p): samples[math.ceil(len(samples) * p / 100) - 1] if samples else None for p in (50, 95, 99)
    }


def replay_lag(direction, seconds):
    """水位仅按连续提交推进。乱序及重复不能计为有效追平。"""
    fields(direction, "applied source added commits")
    start = integer(direction["applied"])
    last = integer(direction["source"], start) + integer(direction["added"])
    ids = array(direction["commits"], 100000, 0)
    changes = {value for value in ids if integer(value, 1, last) > start}
    through = start
    while through + 1 in changes:
        through += 1
    net = through - start - direction["added"]
    gap = last - through
    return {
        "backlog": gap,
        "processedPerSec": (through - start) / seconds,
        "addedPerSec": direction["added"] / seconds,
        "replays": len(ids) - len(changes),
        "blocked": bool(gap and net <= 0),
        "catchUpSeconds": (gap * seconds / net if net > 0 else None) if gap else 0,
    }


def window(plan, run, rate, attempt, receipts):
    fields(run, "rate attempt samples lag freezeUs peakBytes")
    require(integer(run["rate"]) == rate and integer(run["attempt"]) == attempt)
    count = rate * plan["seconds"]
    events, states, bills = [], Counter(), 0
    cost, end = 0, plan["seconds"] * 1000000
    latency, first, queue = [], [], []
    per_tenant = defaultdict(list)
    samples = array(run["samples"], count, count)
    for i, sample in enumerate(samples):
        fields(sample, "index tenant status sentUs firstUs endUs receipt chargeMicros")
        require(integer(sample["index"]) == i)
        tenant = token(sample["tenant"])
        require(tenant == plan["tenants"][i % len(plan["tenants"])])
        due = i * 1000000 // rate
        status = sample["status"]
        require(status in ("OK", "REJECTED", "TIMEOUT", "ERROR", "UNSENT", "UNSAFE"))
        states[status] += 1
        per_tenant[tenant].append(None)
        if sample["receipt"] is not None:
            key = token(sample["receipt"])
            require(key not in receipts and status != "UNSENT")
            receipts.add(key)
            bills += 1
            cost += integer(sample["chargeMicros"])
        else:
            require(sample["chargeMicros"] is None)
        if status == "UNSENT":
            require(all(sample[k] is None for k in ("sentUs", "firstUs", "endUs")))
            continue
        sent = integer(sample["sentUs"], due)
        finished = integer(sample["endUs"], sent + 1)
        events.extend(((sent, 1), (finished, -1)))
        queue.append(sent - due)
        end = max(end, finished)
        if sample["firstUs"] is not None:
            first_at = integer(sample["firstUs"], sent, finished)
        if status == "OK":
            require(sample["firstUs"] is not None)
            latency.append(finished - due)
            first.append(first_at - due)
            per_tenant[tenant][-1] = finished - due
    inflight = peak = 0
    for _, delta in sorted(events):
        inflight += delta
        peak = max(peak, inflight)
    lag = None
    if run["lag"] is not None:
        fields(run["lag"], "forward reverse")
        lag = {k: replay_lag(v, plan["seconds"]) for k, v in run["lag"].items()}
    require(set(per_tenant) == set(plan["tenants"]))
    # 逐租户判定，报告只含冻结顺序，不展示租户标识。
    tenants = []
    for tenant in dict.fromkeys(plan["tenants"]):
        successful = [t for t in per_tenant[tenant] if t is not None]
        failures = len(per_tenant[tenant]) - len(successful)
        pct = distribution(successful)
        ok = bool(
            successful
            and pct["p95"] <= plan["p95Us"]
            and pct["p99"] <= plan["p99Us"]
            and failures * 1000000 <= plan["maxErrorPpm"] * len(per_tenant[tenant])
        )
        tenants.append({"passed": ok, "success": len(successful), "failed": failures, "latencyUs": pct})
    complete = bills == count - states["UNSENT"] and bool(bills)
    measured = all(run[k] is not None for k in ("lag", "freezeUs", "peakBytes"))
    for key in ("freezeUs", "peakBytes"):
        if run[key] is not None:
            integer(run[key])
    hard_stop = bool(
        states["UNSAFE"] or (run["peakBytes"] or 0) >= plan["storageLimitBytes"] or cost >= plan["budgetMicros"]
    )
    ok = (
        not hard_stop
        and complete
        and measured
        and peak <= plan["maxInFlight"]
        and run["freezeUs"] <= plan["maxFreezeUs"]
        and all(t["passed"] for t in tenants)
        and not any(v["blocked"] for v in lag.values())
    )
    return {
        "rate": rate,
        "attempt": attempt,
        "passed": ok,
        "hardStop": hard_stop,
        "requested": count,
        "sent": count - states["UNSENT"],
        "counts": dict(states),
        "peakInFlight": peak,
        "successPerSec": states["OK"] * 1000000 / end,
        "tenants": tenants,
        "lag": lag,
        "latencyUs": distribution(latency),
        "firstUs": distribution(first),
        "queueUs": distribution(queue),
        "freezeUs": run["freezeUs"],
        "peakBytes": run["peakBytes"],
        "billComplete": complete,
        "observedMicros": cost,
        "microsPerSuccess": ratio(cost, states["OK"]) if complete else None,
    }


def capacity(plan, observations):
    fields(
        plan,
        "schema seconds rates repeats tenants maxInFlight p95Us p99Us maxErrorPpm "
        "maxFreezeUs storageLimitBytes budgetMicros currency",
    )
    rows = array(pair(plan, observations, "capacity"), 1000)
    rates = [integer(r, 1, 100000) for r in array(plan["rates"], 32)]
    require(rates == sorted(set(rates)))
    repeat = integer(plan["repeats"], 3, 30)
    seconds = integer(plan["seconds"], 1, 86400)
    require(len(rows) == repeat * len(rates) and rates[-1] * seconds <= 100000)
    for value in array(plan["tenants"], rates[0] * seconds):
        token(value)
    for k in ("maxInFlight", "p95Us", "p99Us", "storageLimitBytes", "budgetMicros"):
        integer(plan[k], 1)
    require(plan["p99Us"] >= plan["p95Us"] and re.fullmatch("[A-Z]{3}", plan["currency"]))
    integer(plan["maxErrorPpm"], 0, 999999)
    integer(plan["maxFreezeUs"])
    reports, receipts = [], set()
    stable, spent, passing = 0, 0, True
    for rate in rates:
        for attempt in range(1, repeat + 1):
            report = window(plan, rows[len(reports)], rate, attempt, receipts)
            spent += report["observedMicros"]
            if spent >= plan["budgetMicros"]:
                report.update(hardStop=True, passed=False)
            passing = passing and report["passed"]
            reports.append(report)
        if passing:
            stable = rate
    return {
        "windows": reports,
        "stableScheduledRps": stable,
        "passed": passing,
        "billedMicros": spent if all(r["billComplete"] for r in reports) else None,
        "observedMicros": spent,
        "currency": plan["currency"],
        "productionDecision": "HOLD",
    }


def recovery(plan, observations):
    """按共同水位对照各存储。源站隔离、删除追平、账务和权限均为硬条件。"""
    fields(plan, "schema source destination hardware build owner frozenAt maxRtoMs maxRpoMs maxMissing deleted")
    for k in ("source","destination","hardware","build","owner"):
        token(plan[k])
    require(plan["source"] != plan["destination"])
    deleted = {token(k) for k in array(plan["deleted"], 100000)}
    require(len(deleted)==len(plan["deleted"]))
    stores = {"originals","jobs","registry","catalog","vectors","search","graph","iam",
              "approvals","keyRefs","ledger","receipts","deletions"}
    rows = array(pair(plan, observations, "recovery"), 1)
    row = rows[0]
    fields(row,"source destination hardware build offline failureAt backupAt confirmedAt recoveredAt confirmedSeq recoveredSeq "
               "firstValidAt fullCapacityAt authMatches contentMatches billingMatches stores")
    require(all(plan[k]==row[k] for k in ("hardware","build","source","destination")))
    require(integer(plan["frozenAt"]) < integer(row["backupAt"]) <= integer(row["recoveredAt"])
            <= integer(row["confirmedAt"]) <= integer(row["failureAt"])
            <= integer(row["firstValidAt"]) <= integer(row["fullCapacityAt"]))
    require(set(row["stores"])==stores)
    missing=integer(row["confirmedSeq"])-integer(row["recoveredSeq"])
    require(missing>=0)
    integrity=all(row[k] is True for k in ("offline","authMatches","contentMatches","billingMatches"))
    for name,source in row["stores"].items():
        fields(source,"through digest expectedDigest absent")
        require(re.fullmatch("[0-9a-f]{64}",source["digest"]) and re.fullmatch("[0-9a-f]{64}",source["expectedDigest"]))
        integrity &= integer(source["through"]) == row["recoveredSeq"] and source["digest"]==source["expectedDigest"]
        if name in ("originals","registry","catalog","vectors","search","graph","iam"):
            absent={token(k) for k in array(source["absent"],100000,0)}
            integrity &= deleted <= absent
    rto=row["firstValidAt"]-row["failureAt"]
    rpo=row["confirmedAt"]-row["recoveredAt"]
    limits=rto<=integer(plan["maxRtoMs"]) and rpo<=integer(plan["maxRpoMs"]) and missing<=integer(plan["maxMissing"])
    return dict(passed=bool(integrity and limits),integrity=integrity,rtoMs=rto if integrity else None,
                fullCapacityMs=row["fullCapacityAt"]-row["failureAt"] if integrity else None,
                rpoMs=rpo,missing=missing,productionDecision="HOLD")


def unique(items):
    result = dict(items)
    require(len(result) == len(items))
    return result


def read(path):
    require(path.is_file() and not path.is_symlink())
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    require(len(data) <= MAX_BYTES)
    return json.loads(data.decode(), object_pairs_hook=unique, parse_constant=lambda _: require(False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("quality", "capacity", "recovery"))
    parser.add_argument("plan", type=Path)
    parser.add_argument("observations", type=Path)
    args = parser.parse_args()
    try:
        fn = {"quality":quality,"capacity":capacity,"recovery":recovery}[args.kind]
        report = fn(read(args.plan), read(args.observations))
        report.update(scope="OFFLINE", package={"quality":"R6","capacity":"R7","recovery":"R5"}[args.kind])
        print(canonical(report))
        return 0 if report["passed"] else 1
    except (ValueError, TypeError, AttributeError, KeyError, OSError, RecursionError, OverflowError):
        print("清单或观察文件无效、越权或不可比，拒绝评分", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
