"""受控区内合并五份分页导出。外部只接收计数、行号与处置原因。"""

import argparse
import itertools
import json
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import timezone, datetime
from pathlib import Path
from typing import Literal

from pydantic import Field
from skills.core import Input, Key, Positive
from skills.engineering import invalid_identity
from v9_history import (
    Evidence,
    ExpectedProbe,
    Observation,
    ProbeResult,
    Registry,
    Resource,
    audit,
    group,
)
from v9_integration import pinned, snapshot
from v9_readiness import date, require


class Version(Input):
    version: Positive
    content: str = Field(pattern="^[0-9a-f]{64}$")
    actor: Key
    at: str
    membership: Key


class Document(Resource):
    kind: Literal["document"]
    versions: list[Version] = Field(min_length=1, max_length=10000)
    deletedAt: str | None = None
    viewers: list[Key]
    probes: list[ExpectedProbe] = Field(min_length=1, max_length=2000)


class Job(Version):
    tenant: Key
    localId: Key
    task: Key
    department: str
    settled: bool
    edit: bool
    registered: bool
    deletedAt: str | None = None


class Member(Input):
    tenant: Key
    subject: Key
    membership: Key
    department: str
    start: str
    end: str | None
    active: bool


class Relation(Input):
    tenant: Key
    legacyKey: str
    relation: Literal[
        "owner", "home_dept", "parent_space", "viewer", "parent", "member"
    ]
    target: str


class Access(Input):
    row: Positive
    position: Positive
    probe: ExpectedProbe
    observedAt: str
    decision: Literal["ALLOW", "DENY", "UNAVAILABLE"]
    version: Positive | None
    leaked: bool


def unique(rows, key):
    out = {key(row): row for row in rows}
    require(len(out) == len(rows))
    return out


def reconcile(plan, source, pin):
    cutoff = date(plan["cutoff"])
    docs = unique(
        [Document.model_validate(v) for v in source["registry"]], lambda d: d.row
    )
    require(docs)
    by_doc = unique(list(docs.values()), lambda d: (d.tenant, d.localId))
    buckets = defaultdict(list)
    for doc in docs.values():
        buckets[group(doc)].append(doc.row)
    jobs = [Job.model_validate(v) for v in source["jobs"]]
    unique(jobs, lambda j: (j.tenant, j.task))
    versions = unique(jobs, lambda j: (j.tenant, j.localId, j.version))
    access = unique(
        [Access.model_validate(v) for v in source["access"]],
        lambda a: (a.row, a.position),
    )
    intervals = defaultdict(list)
    for data in source["organization"]:
        m = Member.model_validate(data)
        require(not invalid_identity(m.department))
        start = date(m.start)
        end = date(m.end) if m.end else datetime.max.replace(tzinfo=timezone.utc)
        require(start < end)
        intervals[m.tenant, m.subject].append((start, end, m))
    for history in intervals.values():
        history.sort(key=lambda x: x[0])
        require(all(a[1] <= b[0] for a, b in itertools.pairwise(history)))

    def member(tenant, subject, at):
        history = intervals.get((tenant, subject), [])
        pos = bisect_right(history, at, key=lambda x: x[0]) - 1
        if pos >= 0 and at < history[pos][1] and history[pos][2].active:
            return history[pos][2]
        return None

    # 部门单父约束与环检查在全量快照上完成，不能按页各自验证。
    parents = {}
    edges = defaultdict(set)
    relations = defaultdict(set)
    for data in source["iam"]:
        r = Relation.model_validate(data)
        prefix = r.tenant + "_"
        require(r.legacyKey.startswith(prefix) and not invalid_identity(r.target))
        key = (r.tenant, r.legacyKey)
        if r.relation == "parent":
            require(key not in parents and r.target.startswith(prefix))
            parents[key] = (r.tenant, r.target)
        elif r.relation == "member":
            m = member(r.tenant, r.target, cutoff)
            require(
                m
                and prefix + m.department == r.legacyKey
                and r.target not in edges[key]
            )
            edges[key].add(r.target)
        else:
            pair = (r.relation, r.target)
            require(pair not in relations[key])
            relations[key].add(pair)
    done = set()
    for node in tuple(parents):
        seen = set()
        while node in parents and node not in done:
            require(node not in seen)
            seen.add(node)
            node = parents[node]
        done.update(seen)

    counts = Counter()
    exceptions = []
    for d in docs.values():
        issues = set()
        key = (d.tenant, d.tenant + "_" + d.localId)
        if len(buckets[group(d)]) != 1:
            issues.add("KEY_COLLISION")
        if "_" in d.tenant or any(
            map(invalid_identity, (d.tenant, d.localId, d.owner, d.department))
        ):
            issues.add("INVALID_IDENTITY")
        if d.versions[0].actor != d.owner:
            issues.add("OWNER_MISMATCH")
        last = d.versions[-1].version
        deleted = d.deletedAt is not None
        creation = versions.get((d.tenant, d.localId, 1))
        previous = None
        for number, v in enumerate(d.versions, 1):
            at = date(v.at)
            require(
                number == v.version
                and at <= cutoff
                and (not previous or previous <= at)
            )
            previous = at
            j = versions.pop((d.tenant, d.localId, number), None)
            if not j:
                issues.add("MISSING_JOB")
                continue
            m = member(d.tenant, v.actor, at)
            if (
                not m
                or m.membership != v.membership
                or m.department != j.department
                or (number == 1 and j.department != d.department)
            ):
                issues.add("HISTORICAL_MEMBERSHIP")
            # 覆盖操作必须有当时的编辑证明，文档归属仍以原始登记为准。
            if any(getattr(v, k) != getattr(j, k) for k in Version.model_fields) or (
                number > 1 and not j.edit
            ):
                issues.add("VERSION_MISMATCH")
            if (
                not j.settled
                or j.registered != (number == last and not deleted)
                or j.deletedAt != (d.deletedAt if number == last else None)
            ):
                issues.add("UNSETTLED_OR_DELETED")
        if deleted:
            require(previous <= date(d.deletedAt) <= cutoff)
        require(len(set(d.viewers)) == len(d.viewers))
        expected = {
            ("owner", d.owner),
            ("home_dept", d.tenant + "_" + d.department),
            ("parent_space", d.tenant + "_default"),
        }
        expected.update(("viewer", user) for user in d.viewers)
        actual = relations.pop(key, set())
        if actual != (set() if deleted else expected):
            issues.add("DIRECT_RELATIONS")
        results = []
        peer = False
        before = {}
        for i, p in enumerate(d.probes, 1):
            require((p.ownerTenant, p.document) == (d.tenant, d.localId))
            a = access.pop((d.row, i), None)
            if not a:
                issues.add("MISSING_ACCESS")
                continue
            when = date(a.observedAt)
            require(when <= cutoff and a.probe == p)
            if (
                a.leaked
                or a.decision == "UNAVAILABLE"
                or (a.decision == "ALLOW") != p.expected
                or a.version != (last if p.expected else None)
            ):
                issues.add("ACCESS_MISMATCH")
            if deleted:
                if p.expected or when < date(d.deletedAt):
                    issues.add("RESURRECTION")
                continue
            if when < previous:
                issues.add("STALE_ACCESS")
            actor = (p.tenant, p.subject, p.action)
            if p.afterRevoke:
                if actor not in before or before[actor] >= when:
                    issues.add("REVOKE_ORDER")
            elif p.expected:
                before[actor] = when
                current = member(p.tenant, p.subject, when)
                if current is None:
                    issues.add("INACTIVE_ACTOR")
                elif (
                    p.tenant == d.tenant
                    and p.subject != d.owner
                    and member(p.tenant, p.subject, cutoff) == current
                    and p.subject not in d.viewers
                    and current.department == d.department
                    and p.subject
                    in edges.get((d.tenant, d.tenant + "_" + d.department), set())
                ):
                    peer = True
            results.append(ProbeResult(position=i, decision=a.decision))
        if deleted:
            if {p.action for p in d.probes} != {"read", "search", "write", "download"}:
                issues.add("MISSING_TOMBSTONE_PROBE")
        else:
            if not peer:
                issues.add("MISSING_DEPARTMENT_PROBE")
            registry = Registry(
                cutoff=plan["cutoff"],
                rows=[
                    Resource.model_validate(
                        d.model_dump(include=set(Resource.model_fields))
                    )
                ],
                probes=d.probes,
            )
            direct = dict(sorted(actual))
            obs = Observation(
                row=d.row,
                legacyKey=key[1],
                taskOwner=creation.actor if creation else "",
                taskDepartment=creation.department if creation else "",
                iamOwner=direct.get("owner", ""),
                iamDepartment=direct.get("home_dept", "").removeprefix(d.tenant + "_"),
                settled=not issues,
            )
            report = audit(
                registry,
                Evidence(
                    cutoff=plan["cutoff"],
                    registryDigest=pin,
                    rows=[obs],
                    results=results,
                ),
                pin,
            )
            if not report["complete"]:
                issues.add("PROBE_AUDIT")
        if issues:
            exceptions.append({"row": d.row, "reasons": sorted(issues)})
        counts["QUARANTINED" if issues else "VERIFIED"] += 1
    orphan = {
        "jobs": len(versions),
        "iam": sum(map(len, relations.values())),
        "access": len(access),
    }
    require(sum(counts.values()) == len(by_doc))
    return {
        "schema": "v9-history-import/1",
        "scope": "OFFLINE",
        "productionDecision": "HOLD",
        "manifest": pin,
        "inputs": {k: len(v) for k, v in source.items()},
        "counts": dict(counts),
        "orphans": orphan,
        "exceptions": exceptions,
        "complete": not exceptions and not any(orphan.values()),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument("--manifest-sha256", required=True)
    args = p.parse_args()
    try:
        plan = pinned(args.manifest, args.manifest_sha256)
        result = reconcile(
            plan, snapshot(plan, args.folder, datetime.now(timezone.utc)), args.manifest_sha256
        )
    except (ValueError, TypeError, KeyError, OSError, OverflowError, RecursionError):
        print('{"error":"INVALID_SNAPSHOT","productionDecision":"HOLD"}')
        return 2
    print(json.dumps(result))
    return int(not result["complete"])


if __name__ == "__main__":
    raise SystemExit(main())
