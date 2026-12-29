"""独立复核第十七批冻结输入、逐例观测和审批回执。无发布权限。"""

import argparse
import json
import re
from datetime import timezone, datetime
from pathlib import Path

from v9_readiness import HEX, ID, date, digest, fields, parse, read, require, review

SOURCES = ("registry", "jobs", "organization", "iam", "access")
# 对应 ACCEPTANCE_DESIGN 的最低用例。R8 是本复核程序自身的反例，另由 CI 验证。
MANDATORY = {
    "R0": ("R0.1-01",),
    "R1": ("R1.1-01", "R1.1-02", "R1.2-01"),
    "R2": ("R2.1-01", "R2.1-02", "R2.2-01", "R2.2-02", "R2.2-03", "R2.2-04"),
    "R3": ("R3.1-01", "R3.1-02"),
    "R6": ("R6.1-01", "R6.2-01", "R6.2-02"),
}
CASE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,95}")
PATHS = {
    "SEARCH",
    "DOWNLOAD",
    "SHARE",
    "LEGACY",
    "CACHE",
    "SESSION",
    "RETRY",
    "SYNC",
    "PUBLISH",
}


def blob(root, ref):
    require(HEX.fullmatch(ref))
    raw = read(root / (ref + ".json"), 32 << 20)
    require(digest(raw) == ref)
    return parse(raw)


def pinned(path, pin):
    raw = read(path)
    require(digest(raw) == pin)
    return parse(raw)


def integer(n):
    require(type(n) is int and 0 <= n < 2**63)
    return n


def baseline(plan, now):
    fields(
        plan,
        "schema runId environment partitionRef artifacts policyRevision cutoff approvedUntil sources",
    )
    require(plan["schema"] == "v9-integration-input/1")
    for key in ("runId", "partitionRef", "environment", "policyRevision"):
        require(ID.fullmatch(plan[key]))
    require(date(plan["cutoff"]) <= now < date(plan["approvedUntil"]))
    artifacts = plan["artifacts"]
    fields(
        artifacts,
        "platformCommit infraCommit authorityCommit images sdk migrations model schema driver",
    )
    for key, value in artifacts.items():
        require(
            re.fullmatch(
                "[0-9a-f]{40}" if key.endswith("Commit") else "[0-9a-f]{64}", value
            )
        )


def snapshot(plan, root, now):
    """各源独立水位，页号、来源与全量清单同时核验，禁止把缺页当空集。"""
    baseline(plan, now)
    fields(plan["sources"], " ".join(SOURCES))
    result = {}
    used = set()
    total = 0
    for name, source in plan["sources"].items():
        fields(source, "sourceRef snapshotRef asOf through count pages approvedUntil")
        require(
            date(plan["cutoff"])
            <= date(source["asOf"])
            <= now
            < date(source["approvedUntil"])
        )
        for key in ("sourceRef", "snapshotRef", "through"):
            require(ID.fullmatch(source[key]))
        require(integer(source["count"]) <= 100000)
        pages = source["pages"]
        require(isinstance(pages, list) and 1 <= len(pages) <= 1024)
        rows = []
        for i, ref in enumerate(pages, 1):
            require(ref not in used)
            used.add(ref)
            page = blob(root, ref)
            fields(page, "runId source snapshotRef through number rows")
            require(
                page["runId"] == plan["runId"]
                and page["source"] == name
                and page["snapshotRef"] == source["snapshotRef"]
                and page["through"] == source["through"]
            )
            require(integer(page["number"]) == i and isinstance(page["rows"], list))
            require(page["rows"] or len(pages) == 1)
            total += len(json.dumps(page).encode())
            require(
                total <= 128 << 20 and len(rows) + len(page["rows"]) <= source["count"]
            )
            rows.extend(page["rows"])
        require(len(rows) == source["count"])
        result[name] = rows
    return result


def isolation(rows):
    """每个旧入口都要有同批可达对照，不能用整个服务故障证明隔离。"""
    require(isinstance(rows, list) and len(rows) == len(PATHS))
    missing = PATHS.copy()
    for row in rows:
        fields(row, "path control decision bytes writes fence previousFence")
        require(row["path"] in missing)
        missing.remove(row["path"])
        require(row["control"] == "ALLOW" and row["decision"] == "DENY")
        require(integer(row["bytes"]) == integer(row["writes"]) == 0)
        require(integer(row["fence"]) > integer(row["previousFence"]))


def operation(plan, records, root, observed, now):
    """比较独立审批、操作事件、目标回执与按原始字节归档的两个事件。"""
    fields(
        plan, "opId fingerprint applicant reviewer operator revision action retainUntil"
    )
    require(
        plan["action"] in ("RECONCILE", "RESUME_READ")
        and HEX.fullmatch(plan["fingerprint"])
    )
    principals = [plan[k] for k in ("applicant", "reviewer", "operator")]
    require(
        all(ID.fullmatch(v) for v in principals)
        and principals[1] not in principals[::2]
    )
    require(ID.fullmatch(plan["opId"]) and integer(plan["revision"]) > 0)
    fields(records, "approval pre target post archive")
    approval = blob(root, records["approval"])
    fields(approval, "request outcome issued expires revoked")
    require(approval["request"] == plan and approval["outcome"] == "APPROVED")
    require(integer(approval["request"]["revision"]) == plan["revision"])
    target = blob(root, records["target"])
    fields(target, "opId fingerprint operator at effects revision")
    require(all(target[k] == plan[k] for k in ("opId", "fingerprint", "operator")))
    require(
        integer(target["revision"]) == plan["revision"]
        and integer(target["effects"]) == 1
    )
    at = date(target["at"])
    require(date(approval["issued"]) <= at < date(approval["expires"]))
    require(approval["revoked"] is None or at < date(approval["revoked"]))
    archive = blob(root, records["archive"])
    fields(
        archive,
        "events writeOnce retainedUntil denialVerified preArchivedAt postArchivedAt",
    )
    require(archive["writeOnce"] is True and archive["denialVerified"] is True)
    require(archive["events"] == [records["pre"], records["post"]])
    require(date(archive["retainedUntil"]) >= date(plan["retainUntil"]) > at)
    require(
        date(archive["retainedUntil"]) > now
        and date(archive["postArchivedAt"]) <= observed
    )
    for seq, key in enumerate(("pre", "post"), 1):
        event = blob(root, records[key])
        fields(event, "opId fingerprint sequence state at receipt")
        require(
            integer(event["sequence"]) == seq
            and event["opId"] == plan["opId"]
            and event["fingerprint"] == plan["fingerprint"]
        )
        if seq == 1:
            require(
                event["state"] == "PENDING" and event["receipt"] == records["approval"]
            )
            require(
                date(approval["issued"])
                <= date(event["at"])
                <= date(archive["preArchivedAt"])
                <= at
            )
        else:
            require(
                event["state"] == "SUCCEEDED" and event["receipt"] == records["target"]
            )
            require(at <= date(event["at"]) <= date(archive["postArchivedAt"]))


def verify(candidate, register, root, now):
    """复用原有 13 个范围，另验独立冻结的用例集合、制品和原始观测。"""
    fields(register, "schema registration observations")
    require(register["schema"] == "v9-independent/1")
    result = review(candidate, register["registration"], root, now)
    runs = register["observations"]
    require(
        isinstance(runs, dict)
        and set(runs) == {c["runId"] for c in candidate["checks"]}
    )
    for check in candidate["checks"]:
        plan = blob(root, check["inputManifest"])
        fields(plan, "baseline package scope cases")
        frozen = plan["baseline"]
        baseline(frozen, now)
        require(frozen["sources"] and isinstance(frozen["sources"], dict))
        for name, ref in frozen["sources"].items():
            require(ID.fullmatch(name) and HEX.fullmatch(ref))
            blob(root, ref)
        require(all(check[k] == plan[k] for k in ("package", "scope")))
        require(
            check["runId"] == frozen["runId"]
            and check["scope"] == frozen["environment"]
        )
        require(
            all(frozen[k] == candidate[k] for k in ("partitionRef", "policyRevision"))
        )
        require(blob(root, candidate["artifactManifest"]) == frozen["artifacts"])
        require(
            all(
                frozen["artifacts"][k] == candidate[k]
                for k in ("platformCommit", "infraCommit")
            )
        )
        raw = blob(root, runs[check["runId"]])
        fields(raw, "inputManifest runId cases observedAt")
        require(all(raw[k] == check[k] for k in ("runId", "inputManifest")))
        require(date(frozen["cutoff"]) <= date(raw["observedAt"]) <= now)
        cases = plan["cases"]
        require(isinstance(cases, dict) and cases and isinstance(raw["cases"], dict))
        require(
            set(cases) == set(raw["cases"])
            and len(cases) == blob(root, check["evidenceRef"])["tests"]
        )
        package = check["package"]
        require(set(MANDATORY.get(package, ())).issubset(cases))
        if package == "R1":
            require(cases["R1.2-01"] == "ISOLATION")
        if package == "R3":
            require(
                cases["R3.1-01"]
                == {"decision": "DENY", "effects": 0, "unlocked": False}
            )
        for key, expected in cases.items():
            require(CASE.fullmatch(key))
            record = raw["cases"][key]
            fields(record, "status substitute observation")
            require(record["status"] == "PASS" and record["substitute"] is False)
            obs = blob(root, record["observation"])
            fields(obs, "caseId runId data")
            require(obs["caseId"] == key and obs["runId"] == raw["runId"])
            if check["package"] == "R1" and expected == "ISOLATION":
                isolation(obs["data"])
            elif package == "R3" and key != "R3.1-01":
                operation(expected, obs["data"], root, date(raw["observedAt"]), now)
            else:
                require(isinstance(expected, dict) and expected)
                require(
                    json.dumps(expected, sort_keys=True)
                    == json.dumps(obs["data"], sort_keys=True)
                )
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("candidate", "register", "folder"):
        p.add_argument(name, type=Path)
    p.add_argument("--registry-sha256", required=True)
    args = p.parse_args()
    try:
        out = verify(
            parse(read(args.candidate)),
            pinned(args.register, args.registry_sha256),
            args.folder,
            datetime.now(timezone.utc),
        )
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        print(
            '{"error":"INVALID_RUN","eligibleForReview":false,"productionDecision":"HOLD"}'
        )
        return 2
    print(json.dumps(out))
    return int(not out["eligibleForReview"])


if __name__ == "__main__":
    raise SystemExit(main())
