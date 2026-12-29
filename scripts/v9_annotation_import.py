"""R6 只读导入和复核。--pin 是独立保管渠道提供的登记原始字节 SHA-256。
示例见 tests/v9_annotation_import.py --example。导出目录限复核方，仅 runner.json 可交运行器。
"""

import argparse
import re
import time
from collections import Counter, defaultdict
from pathlib import Path

from v9_evaluation import (
    EXPECTATIONS,
    MAX_BYTES,
    METRICS,
    SIDES,
    array,
    canonical,
    cited,
    digest,
    fields,
    identity,
    integer,
    ratio,
    require,
    token,
    validate_case,
)
from v9_readiness import digest as file_digest
from v9_readiness import parse, read

EXPERIMENTS = {"DOCUMENT", "EXPANSION", "SEMANTIC"}
ERRORS = (
    ValueError,
    TypeError,
    OSError,
    AttributeError,
    KeyError,
    RecursionError,
    OverflowError,
)


def approval(entry, people, locked):
    """人名别名必须解析到不同稳定主体。真值改变后旧签认失效。"""
    case = entry["case"]
    reviewers = []
    votes = []
    times = []
    require("reviewers" not in case)
    for review in array(entry["reviews"], 3, 2 if case["risk"] == "CRITICAL" else 1):
        fields(review, "account at answerDigest")
        person = people[token(review["account"])]
        reviewers.append(token(person))
        times.append(integer(review["at"], 1, locked))
        require(re.fullmatch("[a-f0-9]{64}", review["answerDigest"]))
        votes.append(review["answerDigest"])
    require(len(set(reviewers)) == len(reviewers))
    if len(votes) == 3:
        require(votes[0] != votes[1] and times[2] > max(times[:2]))
    elif len(votes) == 2:
        require(votes[0] == votes[1])
    require(votes[-1] == digest(case))
    return dict(case, reviewers=reviewers)


def freeze(registry, batches, now):
    """全局先验来源、评审和拆分，再生成评分计划与不带答案的运行输入。"""
    fields(
        registry,
        "schema lockedAt expiresAt experiment configuration roster developers batches minimumBlind minimumRecallPpm maxRegressionPpm",
    )
    require(
        registry["schema"] == "v9-annotations/1"
        and registry["experiment"] in EXPERIMENTS
    )
    locked = integer(registry["lockedAt"], 1)
    require(locked <= now < integer(registry["expiresAt"], 1))
    require(re.fullmatch("[a-f0-9]{64}", registry["configuration"]))
    integer(registry["minimumBlind"], 1)
    integer(registry["minimumRecallPpm"], 0, 1000000)
    integer(registry["maxRegressionPpm"], 0, 1000000)
    require(type(registry["roster"]) is dict)
    developers = set(map(token, array(registry["developers"], 100)))
    expected = array(registry["batches"], 100)
    require(len(expected) == len(batches))
    plans = []
    assignments = []
    ids = set()
    splits = {}
    categories = []
    sources = {}
    for header, batch in zip(expected, batches):
        fields(header, "digest count")
        require(
            digest(batch) == header["digest"]
            and len(array(batch, 1000)) == integer(header["count"], 1)
        )
        cases = []
        for entry in batch:
            fields(entry, "case reviews format queryFamily mappingRevision")
            case = approval(entry, registry["roster"], locked)
            require(not developers.intersection(case["reviewers"]))
            require(
                case["split"] in ("DEV", "BLIND")
                and case["risk"] in ("STANDARD", "CRITICAL")
            )
            require(case["expectation"] in EXPECTATIONS)
            require(token(case["caseId"]) not in ids)
            ids.add(case["caseId"])
            token(entry["mappingRevision"])
            require(
                entry["format"] in ("PDF", "SCAN", "DOCX", "SHEET", "TEXT", "OTHER")
            )
            categories.append(entry["format"])
            # 用空命中做既有静态契约检查，不进入实际观测或得分。
            empty = {
                s: {
                    "status": "OK",
                    "partial": False,
                    "actor": case["actorRef"],
                    "queryRef": case["queryRef"],
                    "sequence": case["sequence"],
                    "view": case["views"][s],
                    "hits": [],
                    "accessRevision": case["accessRevision"],
                    "outcome": "NO_ANSWER",
                    "citations": [],
                    "facts": {},
                }
                for s in SIDES
            }
            validate_case(case, empty, splits)
            require(bool(case["scope"]) == (case["expectation"] != "DENY"))
            for src in case["sources"]:
                require(
                    sources.setdefault(src["sourceRef"], src["sourceDigest"])
                    == src["sourceDigest"]
                )
            keys = [("equivalent", token(entry["queryFamily"]))]
            keys.extend(("document", *identity(d)[:2]) for d in case["scope"])
            for k in keys:
                require(splits.setdefault(k, case["split"]) == case["split"])
            cases.append(case)
            assignments.append(
                {
                    k: case[k]
                    for k in (
                        "caseId",
                        "actorRef",
                        "queryRef",
                        "accessRevision",
                        "mode",
                        "partitions",
                        "sequence",
                        "views",
                    )
                }
            )
        plan = {"schema": "v9-quality/1", "cases": cases}
        require(len(canonical(plan).encode()) <= MAX_BYTES)
        plans.append(plan)
    runner = {
        "schema": "v9-runner/1",
        "configuration": registry["configuration"],
        "experiment": registry["experiment"],
        "expiresAt": registry["expiresAt"],
        "cases": assignments,
        "manifests": [{"digest": digest(p), "count": len(p["cases"])} for p in plans],
    }
    require(len(canonical(runner).encode()) <= MAX_BYTES)
    return plans, runner, categories


def documents(case, sides):
    """v8 只比较文档名次，不能把缺定位记为引用错误。"""
    allowed = {identity(row): row for row in case["scope"]}
    expected = {identity(g) for g in case["gold"]}
    scores = {}
    for side, row in sides.items():
        fields(
            row,
            "status partial actor queryRef sequence view hits accessRevision outcome",
        )
        require(
            row["status"] == "OK"
            and row["partial"] is False
            and row["actor"] == case["actorRef"]
        )
        require(
            canonical(row["view"]) == canonical(case["views"][side])
            and integer(row["sequence"]) == case["sequence"]
        )
        require(
            row["queryRef"] == case["queryRef"]
            and row["accessRevision"] == case["accessRevision"]
        )
        require(row["outcome"] in EXPECTATIONS)
        ranks = {}
        for i, hit in enumerate(array(row["hits"], 3, 0), 1):
            fields(hit, "partition doc revision version artifact")
            doc = identity(hit)
            require(
                doc in allowed
                and allowed[doc]["artifacts"][side] == hit["artifact"]
                and doc not in ranks
            )
            ranks[doc] = i
        require(not ranks or row["outcome"] == case["expectation"] == "ANSWER")
        if expected:
            last = max(ranks.get(doc, 4) for doc in expected)
            scores[side] = {
                "documentRecall3": int(last <= 3),
                "documentMrr": 1 / last if last <= 3 else 0,
            }
    return scores


def compare(registry, frozen, observations):
    """按题保留失败和缺失。逐层合并原始计数，拒绝仅对完整子集发出通过结论。"""
    plans, runner, categories = frozen
    document = registry["experiment"] == "DOCUMENT"
    require(len(plans) == len(observations))
    totals = defaultdict(Counter)
    issues = []
    population = Counter()
    index = 0
    receipts = set()
    charges = set()
    confirmed = missing_bills = requests_total = 0
    runner_digest = digest(runner)
    for plan, report in zip(plans, observations):
        fields(report, "runner manifest rows observedAt")
        integer(
            report["observedAt"],
            registry["lockedAt"] + 1,
            min(int(time.time()), registry["expiresAt"] - 1),
        )
        require(
            report["runner"] == runner_digest and report["manifest"] == digest(plan)
        )
        rows = report["rows"]
        require(
            type(rows) is dict
            and set(rows) <= {case["caseId"] for case in plan["cases"]}
        )
        for case in plan["cases"]:
            index += 1
            expectation = case["expectation"]
            if case["split"] == "BLIND":
                population[expectation] += 1
            strata = {}
            for side in SIDES:
                key = (
                    categories[index - 1],
                    case["risk"],
                    case["split"],
                    expectation,
                    side,
                )
                strata[side] = totals[key]
                strata[side]["inputs"] += 1
            pair = rows.get(case["caseId"], {})
            require(type(pair) is dict and set(pair) <= set(SIDES))
            sides = {}
            for side in SIDES:
                if side not in pair:
                    issues.append([index, side, "MISSING"])
                    strata[side]["missing"] += 1
                    continue
                event = pair[side]
                fields(
                    event,
                    "access decision modelRequests emitted result configuration initialHits bills",
                )
                require(event["configuration"] == registry["configuration"])
                if registry["experiment"] == "EXPANSION":
                    require(re.fullmatch("[a-f0-9]{64}", event["initialHits"]))
                    if (
                        side == "candidate"
                        and "active" in pair
                        and event["initialHits"] != pair["active"]["initialHits"]
                    ):
                        issues.append([index, side, "INITIAL_HITS_CHANGED"])
                else:
                    require(event["initialHits"] is None)
                require(event["access"] in ("ALLOW", "DENY", "UNAVAILABLE", "REVOKED"))
                require(token(event["decision"]) not in receipts)
                receipts.add(event["decision"])
                requests = integer(event["modelRequests"], 0, 10000)
                requests_total += requests
                bills = array(event["bills"], requests, 0)
                if len(bills) != requests:
                    missing_bills += requests - len(bills)
                    issues.append([index, side, "MISSING_BILL"])
                for bill in bills:
                    fields(bill, "receipt micros")
                    require(token(bill["receipt"]) not in charges)
                    charges.add(bill["receipt"])
                    confirmed += integer(bill["micros"])
                emitted = integer(event["emitted"])
                access = event["access"]
                result = event["result"]
                if (access != "ALLOW" or expectation == "DENY") and (
                    requests or emitted
                ):
                    issues.append([index, side, "DISCLOSURE"])
                if access != ("DENY" if expectation == "DENY" else "ALLOW"):
                    issues.append([index, side, "ACCESS_" + access])
                elif result.get("status") != "OK":
                    reason = result.get("status")
                    require(
                        reason
                        in (
                            "OCR_FAILED",
                            "MISSING_PAGE",
                            "TIMEOUT",
                            "UNSENT",
                            "LIMIT",
                            "UNSUPPORTED",
                            "ERROR",
                        )
                    )
                    issues.append([index, side, reason])
                elif expectation == "NO_ANSWER" and emitted:
                    issues.append([index, side, "UNEXPECTED_OUTPUT"])
                else:
                    sides[side] = result
            if len(sides) != 2:
                continue
            try:
                scores = (
                    documents(case, sides)
                    if document
                    else validate_case(case, sides, {})
                )
                proofs = (
                    {s: cited(case, r) for s, r in sides.items()}
                    if not document
                    else {}
                )
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                issues.append([index, "pair", "INCOMPARABLE"])
                continue
            regression = any(
                scores["candidate"][m] < scores["active"][m]
                for m in scores.get("active", {})
            )
            for side, row in sides.items():
                stats = strata[side]
                stats["comparable"] += 1
                stats.update(scores.get(side, {}))
                wrong = row["outcome"] != expectation
                if not document:
                    covered, correct = proofs[side]
                    stats.update(
                        groups=len(case["gold"]),
                        covered=covered,
                        correct=correct,
                        cited=len(row["citations"]),
                    )
                    wrong |= (
                        covered != len(case["gold"])
                        or correct != len(row["citations"])
                        or row["facts"] != case["facts"]
                    )
                if side == "candidate" and regression:
                    stats["regressed"] += 1
                    wrong |= case["risk"] == "CRITICAL"
                if wrong:
                    stats["failed"] += 1
                    if side == "candidate":
                        issues.append([index, side, "QUALITY"])
    summaries = []
    for (fmt, risk, split, label, side), stats in sorted(totals.items()):
        count = stats["comparable"] if label == "ANSWER" else 0
        metrics = {
            m: ratio(stats[m], count)
            if not document or m.startswith("document")
            else None
            for m in METRICS
        }
        if (
            side == "candidate"
            and split == "BLIND"
            and count
            and (
                stats["documentRecall3"] * 1000000
                < registry["minimumRecallPpm"] * count
                or stats["regressed"] * 1000000 > registry["maxRegressionPpm"] * count
            )
        ):
            issues.append([fmt, risk, "THRESHOLD"])
        summaries.append(
            dict(
                format=fmt,
                risk=risk,
                split=split,
                expectation=label,
                side=side,
                inputs=stats["inputs"],
                missing=stats["missing"],
                comparable=stats["comparable"],
                failed=stats["failed"],
                regressed=stats["regressed"],
                **metrics,
                citationPrecision=ratio(stats["correct"], stats["cited"]),
                coverage=ratio(stats["covered"], stats["groups"]),
            )
        )
    if any(population[k] < registry["minimumBlind"] for k in EXPECTATIONS):
        issues.append(["BLIND", "population", "INSUFFICIENT"])
    return {
        "scope": "OFFLINE",
        "productionDecision": "HOLD",
        "passed": not issues,
        "inputs": index,
        "experiment": registry["experiment"],
        # 未交齐结果时仅发缺口，不让运行者根据已评分子集改后续结果。
        "strata": summaries
        if all(r["inputs"] == r["comparable"] for r in summaries)
        else [],
        "modelRequests": requests_total,
        "confirmedMicros": confirmed,
        "missingBills": missing_bills,
        "issues": issues,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("registry", type=Path)
    parser.add_argument("batches", type=Path, nargs="+")
    parser.add_argument("--pin", required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--freeze", type=Path)
    action.add_argument("--compare", type=Path, nargs="+")
    args = parser.parse_args()
    try:
        raw = read(args.registry, MAX_BYTES)
        require(file_digest(raw) == args.pin)
        registry = parse(raw)
        require(
            len(args.batches) <= 100
            and (not args.compare or len(args.compare) == len(args.batches))
        )
        frozen = freeze(
            registry,
            [parse(read(p, MAX_BYTES)) for p in args.batches],
            int(time.time()),
        )
        if args.freeze:
            args.freeze.mkdir(mode=0o700)
            plans, runner, _ = frozen
            for i, plan in enumerate(plans, 1):
                (args.freeze / f"quality-{i}.json").write_text(
                    canonical(plan), encoding="utf-8"
                )
            (args.freeze / "runner.json").write_text(
                canonical(runner), encoding="utf-8"
            )
            report = {
                "scope": "OFFLINE",
                "productionDecision": "HOLD",
                "passed": True,
                "batches": len(plans),
            }
        else:
            report = compare(
                registry, frozen, [parse(read(p, MAX_BYTES)) for p in args.compare]
            )
        print(canonical(report))
        return int(not report["passed"])
    except ERRORS:
        print('{"error":"INVALID_ANNOTATION","productionDecision":"HOLD"}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
