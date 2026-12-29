"""独立保管方执行封题与成对复核。只把 runner 传给运行者。"""

import argparse
import json
import random
import re
import time
from collections import Counter
from pathlib import Path

from v9_annotation_import import ERRORS, compare, freeze
from v9_evaluation import (
    EXPECTATIONS,
    MAX_BYTES,
    canonical,
    digest,
    fields,
    integer,
    token,
)
from v9_readiness import digest as raw_digest
from v9_readiness import parse, read, require


def validate(policy, registry, batches, now):
    """先验证全量题库和每类下限，禁止从子集推断总体。"""
    fields(
        policy,
        "schema configurationInputDigest comparison quotas minByExpectation forbiddenFamilies seed currency priceRevision maxCalls maxMicros stopOwner acceptedBy expiresAt",
    )
    require(
        policy["schema"] == "blind-policy/1"
        and policy["comparison"] == registry["experiment"]
    )
    require(re.fullmatch("[0-9a-f]{64}", policy["configurationInputDigest"]))
    require(
        registry["configuration"]
        == digest([policy["configurationInputDigest"], digest(policy)])
    )
    require(
        registry["expiresAt"] <= integer(policy["expiresAt"])
        and policy["currency"] == "USD"
    )
    for k in ("priceRevision", "stopOwner", "configurationInputDigest"):
        token(policy[k])
    require(token(policy["acceptedBy"]) not in registry["developers"])
    for k in ("seed", "maxCalls", "maxMicros"):
        integer(policy[k])
    frozen = freeze(registry, batches, now)
    blind = [r for batch in batches for r in batch if r["case"]["split"] == "BLIND"]
    require(isinstance(policy["forbiddenFamilies"], list))
    require(
        not {r["case"]["family"] for r in blind}.intersection(
            policy["forbiddenFamilies"]
        )
    )
    counts = Counter(r["case"]["expectation"] for r in blind)
    require(set(policy["minByExpectation"]) == EXPECTATIONS)
    for label in EXPECTATIONS:
        require(counts[label] >= integer(policy["minByExpectation"][label], 1))
    quota = {}
    for q in policy["quotas"]:
        fields(q, "format risk expectation minCount")
        key = q["format"], q["risk"], q["expectation"]
        require(key not in quota)
        quota[key] = integer(q["minCount"], 1)
    strata = Counter(
        (r["format"], r["case"]["risk"], r["case"]["expectation"]) for r in blind
    )
    require(
        strata.keys() == quota.keys() and all(strata[k] >= n for k, n in quota.items())
    )
    return frozen


def review(policy, registry, batches, observations, now):
    """按文档族做配对重采样。这里仅评估检索召回，业务正确性另需独立裁决。"""
    frozen = validate(policy, registry, batches, now)
    result = compare(registry, frozen, observations)
    if (
        result["modelRequests"] > policy["maxCalls"]
        or result["confirmedMicros"] > policy["maxMicros"]
    ):
        result["issues"].append(["run", "budget", "EXCEEDED"])
        result["passed"] = False
    if not result["passed"]:
        return result
    groups = {}
    for plan, obs in zip(frozen[0], observations, strict=True):
        for c in plan["cases"]:
            if c["split"] != "BLIND" or c["expectation"] != "ANSWER":
                continue
            pair = obs["rows"][c["caseId"]]
            from v9_annotation_import import documents, validate_case

            sides = {s: item["result"] for s, item in pair.items()}
            scores = (
                documents(c, sides)
                if policy["comparison"] == "DOCUMENT"
                else validate_case(c, sides, {})
            )
            group = groups.setdefault(c["family"], [0, 0])
            group[0] += (
                scores["candidate"]["documentRecall3"]
                - scores["active"]["documentRecall3"]
            )
            group[1] += 1
    values = [groups[k] for k in sorted(groups)]
    result["families"] = len(values)
    result["recallDelta95"] = None
    if 1 < len(values) <= 5000:
        rng = random.Random(policy["seed"])
        sample = []
        for _ in range(2000):
            pairs = rng.choices(values, k=len(values))
            sample.append(sum(a for a, b in pairs) / sum(b for a, b in pairs))
        sample.sort()
        result["recallDelta95"] = [sample[49], sample[1949]]
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("policy", type=Path)
    p.add_argument("registry", type=Path)
    p.add_argument("batch", nargs="+", type=Path)
    p.add_argument("--pin", required=True)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--freeze", type=Path)
    mode.add_argument("--compare", type=Path, nargs="+")
    a = p.parse_args()
    try:
        raw = read(a.registry, MAX_BYTES)
        require(raw_digest(raw) == a.pin)
        reg = parse(raw)
        policy = parse(read(a.policy))
        require(0 < len(a.batch) <= 100)
        batches = [parse(read(f, MAX_BYTES)) for f in a.batch]
        now = int(time.time())
        if a.freeze:
            _, runner, _ = validate(policy, reg, batches, now)
            with a.freeze.open("x", encoding="utf-8") as f:
                f.write(canonical(runner))
            result = {
                "passed": True,
                "productionDecision": "HOLD",
                "runner": digest(runner),
            }
        else:
            require(len(a.compare) == len(batches))
            result = review(
                policy,
                reg,
                batches,
                [parse(read(f, MAX_BYTES)) for f in a.compare],
                now,
            )
        print(json.dumps(result, ensure_ascii=False))
        return int(not result["passed"])
    except ERRORS:
        print('{"error":"INVALID_BLIND_INPUT","productionDecision":"HOLD"}')
        return 2


if __name__ == "__main__":
    import os

    os.umask(0o077)
    raise SystemExit(main())
