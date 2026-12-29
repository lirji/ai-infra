"""按外部冻结清单复算上下文策略、路由机会和推理实测，不触发模型调用。"""
import argparse
from collections import Counter
from decimal import Decimal
from pathlib import Path

from router_pilot import CATEGORIES
from v9_evaluation import array, canonical, digest, fields, integer, require, token
from v9_readiness import digest as raw_digest, parse, read


def ratio(n, d):
    return str(Decimal(n) / d) if d else None


def context(m):
    """候选由应用在目标模型完成分词及序列化测量。只比较保持必要事实的候选。"""
    fields(m, "schema scope now remainingMs remainingNano modelLimit outputReserve hardBytes expectedUses required pairs candidates")
    scope = token(m["scope"])
    now = integer(m["now"])
    n = integer(m["expectedUses"], 1, 10000)
    limit = integer(m["modelLimit"], 1) - integer(m["outputReserve"], 1)
    required = {token(r) for r in array(m["required"], 4096)}
    pairs = [set(array(pair, 2, 2)) for pair in array(m["pairs"], 4096, 0)]
    require(all(len(pair) == 2 for pair in pairs))
    options, rejected = [], {}
    order = ("FULL", "WINDOW", "RECALL", "SUMMARY")
    seen = set()
    for c in array(m["candidates"], 4):
        fields(c, "strategy scope expires refs tokens bytes setupNano firstNano reuseNano extraMs qualityApproved")
        strategy = c["strategy"]
        require(strategy in order and strategy not in seen)
        seen.add(strategy)
        refs = {token(r) for r in array(c["refs"], 8192)}
        require(len(refs) == len(c["refs"]))
        cost = integer(c["setupNano"]) + integer(c["firstNano"]) + (n - 1) * integer(c["reuseNano"])
        if c["scope"] != scope or integer(c["expires"]) <= now:
            rejected[strategy] = "SCOPE"
        elif not required <= refs or any(pair & refs and not pair <= refs for pair in pairs):
            rejected[strategy] = "FACT_GAP"
        elif c["qualityApproved"] is not True:
            rejected[strategy] = "QUALITY"
        elif integer(c["tokens"], 1) > limit or integer(c["bytes"], 1) > integer(m["hardBytes"], 1):
            rejected[strategy] = "LIMIT"
        elif cost > integer(m["remainingNano"]) or integer(c["extraMs"]) >= integer(m["remainingMs"]):
            rejected[strategy] = "BUDGET"
        else:
            options.append((cost, order.index(strategy), c))
    result = dict(planDigest=digest(m), rejected=rejected, decision="HOLD")
    if options:
        cost, _, chosen = min(options)
        result.update(strategy=chosen["strategy"], keptRefs=chosen["refs"], afterTokens=chosen["tokens"],
                      expectedNano=str(cost), decision="REVIEW")
    return result


def eligibility(m):
    """按首个排除原因互斥计数，未计价或没有同题配对不外推收益。"""
    fields(m, "schema project pair cutoff expires rows")
    project = integer(m["project"], 1)
    require(len(set(array(m["pair"], 2, 2))) == 2)
    valid = integer(m["cutoff"]) < integer(m["expires"])
    seen, excluded = set(), Counter()
    billed = eligible = eligible_cost = upper = unknown = 0
    for r in array(m["rows"], 20000):
        fields(r, "id project pair auto explicit approvedPair inBucket tool structured stream highRisk compatible "
                  "category strongNano economyNano qualityEvidence")
        require(token(r["id"]) not in seen and integer(r["project"]) == project and r["pair"] == m["pair"])
        seen.add(r["id"])
        if r["strongNano"] is None:
            unknown += 1
        else:
            billed += integer(r["strongNano"])
        checks = (
            ("FIXED", r["auto"] is True and r["explicit"] is False),
            ("PAIR", r["approvedPair"] is True and r["inBucket"] is True),
            ("MODE", all(r[k] is False for k in ("tool", "structured", "stream"))),
            ("RISK", r["highRisk"] is False and r["category"] in CATEGORIES),
            ("CAPABILITY", r["compatible"] is True),
            ("UNPRICED", r["strongNano"] is not None and r["economyNano"] is not None),
            ("QUALITY", r["qualityEvidence"] is True), ("EXPIRED", valid))
        reason = next((key for key, passed in checks if not passed), None)
        if reason:
            excluded[reason] += 1
            continue
        eligible += 1
        eligible_cost += r["strongNano"]
        upper += max(0, r["strongNano"] - integer(r["economyNano"]))
    return dict(decision="REVIEW" if upper else "HOLD", planDigest=digest(m), total=len(seen), eligible=eligible,
                excluded=dict(excluded), unpriced=unknown, pricedShare=ratio(eligible_cost, billed),
                share=ratio(eligible, len(seen)), upperNano=str(upper), shadowOnly=True)


def percentile(values, percent):
    if values:
        return sorted(values)[(len(values)*percent + 99)//100 - 1]
    return None


def engine(m):
    """帧级时钟不用于逐令牌延迟。缺失时间或不足两个词元时不计入有效吞吐。"""
    fields(m, "schema run dataset config intervalUs firstLimitUs totalLimitUs tpotLimitUs costNano samples")
    for k in ("run", "dataset", "config"):
        token(m[k])
    interval = integer(m["intervalUs"], 1)
    first, total, tpot, seen = [], [], [], set()
    output = good = failed = effective = 0
    tenants, passed = Counter(), Counter()
    for r in array(m["samples"], 100000):
        fields(r, "ordinal tenant status correct firstUs totalUs lastTokenUs tokens")
        require(integer(r["ordinal"]) not in seen)
        seen.add(r["ordinal"])
        tenant = token(r["tenant"])
        tenants[tenant] += 1
        total.append(integer(r["totalUs"], 1, interval))
        require(r["status"] in ("OK", "FAILED", "TIMEOUT"))
        output += integer(r["tokens"])
        if r["status"] != "OK":
            failed += 1
            continue
        first.append(integer(r["firstUs"], 0, total[-1]))
        count = integer(r["tokens"], 1)
        if count < 2 or r["lastTokenUs"] is None:
            continue
        span = integer(r["lastTokenUs"], first[-1], total[-1]) - first[-1]
        tpot.append(Decimal(span) / (count - 1))
        if (r["correct"] is True and first[-1] <= integer(m["firstLimitUs"])
                and total[-1] <= integer(m["totalLimitUs"])
                and span <= integer(m["tpotLimitUs"]) * (count - 1)):
            good += 1
            effective += count
            passed[tenant] += 1
    metrics = {k: {str(p): str(percentile(v, p)) if v else None for p in (95, 99)}
               for k, v in (("firstUs", first), ("totalUs", total), ("tpotUs", tpot))}
    cost = m["costNano"]
    return dict(decision="REVIEW" if cost is not None and effective and len(tpot) + failed == len(seen) else "HOLD",
                planDigest=digest(m), latency=metrics, samples=len(seen), failed=failed, measuredTpot=len(tpot),
                worstTenantShare=str(min(Decimal(passed[k]) / n for k, n in tenants.items())),
                outputPerSecond=ratio(output * 1000000, interval), goodPerSecond=ratio(good * 1000000, interval),
                nanoPerMillion=ratio(integer(cost) * 1000000, effective) if cost is not None else None)


KINDS = {"context-plan/1": context, "route-coverage/1": eligibility, "engine-samples/1": engine}

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--pin", required=True)
    args = parser.parse_args()
    try:
        raw = read(args.input, 32 * 1024**2)
        require(raw_digest(raw) == args.pin)
        m = parse(raw)
        result = KINDS[m["schema"]](m)
    except (ValueError, KeyError, TypeError, OSError, ArithmeticError, RecursionError, AttributeError):
        print('{"decision":"HOLD","reason":"INVALID_INPUT"}')
        raise SystemExit(2)
    print(canonical(result))
    raise SystemExit(int(result["decision"] == "HOLD"))
