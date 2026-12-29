"""合并独立历史登记和任务、IAM、探针观测。仅输出序号，不修改任何权限。"""

import argparse
import json
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Literal

from pydantic import Field
from skills.__main__ import LIMIT
from skills.core import Input, Key, Positive
from skills.engineering import Permission, Probe, V1Resource, invalid_identity
from v9_readiness import digest, parse, read, require


class Resource(V1Resource):
    row: Positive
    owner: str = Field(min_length=1, max_length=256)
    department: str = Field(min_length=1, max_length=256)


class Observation(Input):
    row: Positive
    legacyKey: str = Field(min_length=1, max_length=385)
    taskDepartment: str
    taskOwner: str
    iamDepartment: str
    iamOwner: str
    settled: bool


class ExpectedProbe(Input):
    subject: Key
    tenant: Key
    ownerTenant: Key
    document: Key
    action: Literal["read", "search", "write", "download"]
    expected: bool
    afterRevoke: bool = False


class ProbeResult(Input):
    position: Positive
    decision: Literal["ALLOW", "DENY", "UNAVAILABLE"]


class Registry(Input):
    cutoff: str = Field(min_length=1, max_length=96)
    rows: list[Resource] = Field(min_length=1, max_length=100000)
    probes: list[ExpectedProbe] = Field(max_length=100000)


class Evidence(Input):
    registryDigest: str = Field(pattern=r"^[0-9a-f]{64}$")
    cutoff: str
    results: list[ProbeResult] = Field(max_length=100000)
    rows: list[Observation] = Field(max_length=100000)


def group(row):
    # 保留原值用于判权。仅用折叠键保守聚集可能的排序规则冲突。
    key = row.tenant + "_" + row.localId
    return row.kind, unicodedata.normalize("NFC", key.rstrip().casefold())


def audit(registry, evidence, registry_digest):
    require(evidence.registryDigest == registry_digest)
    require(registry.cutoff == evidence.cutoff)
    expected = {r.row: r for r in registry.rows}
    actual = {r.row: r for r in evidence.rows}
    require(len(expected) == len(registry.rows) and len(actual) == len(evidence.rows))
    groups, observations = defaultdict(list), defaultdict(list)
    identities = set()
    for r in expected.values():
        identity = (r.kind, r.tenant, r.localId)
        require(identity not in identities)
        identities.add(identity)
        groups[group(r)].append(r)
    results = {o.position: o.decision for o in evidence.results}
    require(
        len(results) == len(evidence.results)
        and max(results, default=0) <= len(registry.probes)
    )
    incomplete = set()
    for position, p in enumerate(registry.probes, 1):
        key = ("document", p.ownerTenant, p.document)
        require(key in identities)
        bucket = group(V1Resource(kind=key[0], tenant=key[1], localId=key[2]))
        if results.get(position) not in ("ALLOW", "DENY"):
            incomplete.add(bucket)
        else:
            observations[bucket].append(
                Probe(**p.model_dump(), observed=results[position] == "ALLOW")
            )
    # 孤立关系不能消失在内连接中。
    orphan = sorted(actual.keys() - expected.keys())
    counts = Counter()
    decisions = []
    for key, rows in groups.items():
        problems = {"PROBES_INCOMPLETE"} if key in incomplete else set()
        probes = observations[key]
        if len(rows) > 1:
            problems.add("KEY_COLLISION")
        for r in rows:
            obs = actual.get(r.row)
            if invalid_identity(r.department) or invalid_identity(r.owner):
                problems.add("LOSSY_IDENTITY")
            if obs is None:
                problems.add("MISSING")
                continue
            if not obs.settled:
                problems.add("UNSETTLED")
            if (
                obs.legacyKey != r.tenant + "_" + r.localId
                or obs.taskOwner != r.owner
                or obs.iamOwner != r.owner
                or obs.taskDepartment != r.department
                or obs.iamDepartment != r.department
            ):
                problems.add("OWNERSHIP_MISMATCH")
        # 逐文档确认原所有者、同租户其他获准成员与无权者，避免仅用跨租户拒绝充数。
        if key[0] == "document" and len(rows) == 1:
            owner = rows[0].owner
            allowed = {
                p.subject for p in probes if p.expected and p.tenant == p.ownerTenant
            }
            denied = {
                p.subject
                for p in probes
                if not p.expected and not p.afterRevoke and p.tenant == p.ownerTenant
            }
            if owner not in allowed or not allowed - {owner} or not denied - allowed:
                problems.add("PROBES_INCOMPLETE")
        if len(rows) > 2000 or len(probes) > 2000:
            problems.add("OVERSIZE")
        else:
            # 同组一次校验，撤权前后探针不能拆到不同批次。
            payload = {
                "v1Resources": [
                    r.model_dump(include={"kind", "tenant", "localId"}) for r in rows
                ]
            }
            if probes:
                payload["probes"] = [p.model_dump() for p in probes]
            if len(json.dumps(payload).encode()) > LIMIT:
                problems.add("OVERSIZE")
            else:
                result = Permission.model_validate(payload).run()
                if result["status"] != "pass":
                    problems.add("AUDIT_FINDINGS")
                if key[0] == "document" and not all(
                    result["metrics"][name]
                    for name in ("verifiedRevocations", "crossTenant", "expectedAllows")
                ):
                    problems.add("PROBES_INCOMPLETE")
        decision = "VERIFIED"
        if problems:
            decision = (
                "UNRESOLVED"
                if problems <= {"MISSING", "PROBES_INCOMPLETE"}
                else "QUARANTINED"
            )
            decisions.append(
                {
                    "rows": sorted(r.row for r in rows),
                    "reasons": sorted(problems),
                    "decision": decision,
                }
            )
        counts[decision] += len(rows)
    require(sum(counts.values()) == len(expected))
    return {
        "schema": "v9-history/1",
        "scope": "OFFLINE",
        "registryDigest": registry_digest,
        "productionDecision": "HOLD",
        "rows": len(expected),
        "groups": len(groups),
        "probes": len(registry.probes),
        "counts": {s: counts[s] for s in ("VERIFIED", "UNRESOLVED", "QUARANTINED")},
        "orphanRows": orphan,
        "exceptions": decisions,
        "complete": bool(registry.probes) and not orphan and not decisions,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("registry", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--registry-sha256", required=True)
    args = parser.parse_args()
    try:
        frozen = read(args.registry, 32 << 20)
        require(digest(frozen) == args.registry_sha256)
        result = audit(
            Registry.model_validate(parse(frozen)),
            Evidence.model_validate(parse(read(args.evidence, 32 << 20))),
            args.registry_sha256,
        )
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        print('{"error":"INVALID_HISTORY","productionDecision":"HOLD"}')
        return 2
    print(json.dumps(result))
    return int(not result["complete"])


if __name__ == "__main__":
    raise SystemExit(main())
