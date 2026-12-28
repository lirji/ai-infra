"""工程技能。仅从输入证据计算，缺少观测时不推断成功。"""

import math
import re
from collections import Counter, defaultdict
from typing import Annotated, Literal

from pydantic import ConfigDict, Field
from retrieval_evidence import evidence_rank

from .core import Audit, Count, Input, Key, Positive, Rows, Text, index

MetadataText = Annotated[str, Field(max_length=8192)]


class Gold(Input):
    docId: Key
    version: Key
    location: dict[Key, MetadataText] = Field(default_factory=dict, max_length=32)
    row: Positive | None = None
    contains: Text | None = None
    exact: Text | None = None


class Hit(Input):
    docId: Key
    version: Key
    # 保持 KnowledgeQueryService.Hit 的只读字段兼容；模型打分不参与金标判定。
    id: MetadataText | None = None
    score: float | None = None
    displayName: MetadataText | None = None
    category: MetadataText | None = None
    index: MetadataText | None = None
    source: MetadataText | None = None
    sourceMetadata: dict[Key, MetadataText | int] = Field(default_factory=dict, max_length=64)
    text: Text
    shared: bool = False


class Case(Input):
    allowed: list[Key] = Rows
    gold: Gold
    hits: list[Hit] = Field(max_length=100)
    citations: list[Positive] = Field(max_length=100)


class Evidence(Input):
    """按独立标注检查版本、位置、原文、召回和答案引用的命中序号。"""

    cases: list[Case] = Rows

    def run(self):
        a = Audit()
        ranks = []
        correct = 0
        for n, c in enumerate(self.cases, 1):
            allowed = set(c.allowed)
            if c.gold.docId not in allowed:
                raise ValueError("gold_outside_scope")
            gold = c.gold.model_dump(exclude_none=True)
            if any(not value.strip() for value in c.gold.location.values()):
                raise ValueError("missing_annotation")
            if not (c.gold.location or c.gold.contains or c.gold.exact or c.gold.row):
                raise ValueError("missing_annotation")
            hits = [h.model_dump() for h in c.hits]
            denied = {i for i, h in enumerate(c.hits, 1) if h.shared or h.docId not in allowed}
            if denied:
                a.flag("unauthorized_hit", case=n, hits=sorted(denied))
            rank = evidence_rank(hits, gold) if not denied else math.inf
            ranks.append(rank)
            if rank > 3:
                a.flag("miss_top3", case=n)
            if len(set(c.citations)) != len(c.citations):
                raise ValueError("duplicate_citation")
            if not c.citations:
                a.flag("missing_citation", case=n)
            for i in c.citations:
                if i > len(hits) or i in denied or evidence_rank([hits[i - 1]], gold) != 1:
                    a.flag("unsupported_citation", case=n, hit=i)
                else:
                    correct += 1
        count = sum(len(c.citations) for c in self.cases)
        return a.report(
            cases=len(ranks),
            evidenceMRR=round(sum(1 / r for r in ranks) / len(ranks), 6),
            evidenceRecall3=sum(r <= 3 for r in ranks) / len(ranks),
            citationPrecision=correct / count if count else None,
        )


class Block(Input):
    id: Key
    kind: Literal["heading", "code", "text", "cell"]
    text: Text


class ObservedChunk(Input):
    text: Text
    parent: Key | None = None
    lines: list[Positive] | None = Field(default=None, min_length=2, max_length=2)
    expectedLines: list[Positive] | None = Field(default=None, min_length=2, max_length=2)


class BoundaryCase(Input):
    """一个样本只含同一标注范围内的片段。parent 仅在检索实际返回父段时提供。"""

    chunks: list[ObservedChunk] = Field(min_length=1, max_length=200)
    together: list[Text] = Field(default_factory=list, max_length=16)
    repeat: list[Text] = Field(default_factory=list, max_length=16)

    def check(self, a, n):
        groups = defaultdict(set)
        if not self.repeat and len(self.together) < 2 and not any(c.expectedLines for c in self.chunks):
            raise ValueError("missing_annotation")
        if len(self.together) == 1 or len(set(self.together)) != len(self.together):
            raise ValueError("invalid_context")
        for i, c in enumerate(self.chunks, 1):
            for bounds in (c.lines, c.expectedLines):
                if bounds and bounds[0] > bounds[1]:
                    raise ValueError("inverted_interval")
            if c.expectedLines and c.lines != c.expectedLines:
                a.flag("line_range", case=n, chunk=i)
            for j, anchor in enumerate(self.repeat, 1):
                if anchor not in c.text:
                    a.flag("anchor_lost", case=n, chunk=i, anchor=j)
            # 空父编号不能让互不相关的切片共同满足规则与例外。
            group = groups[c.parent if c.parent else i]
            group.update(j for j, part in enumerate(self.together) if part in c.text)
        if self.together and not any(len(found) == len(self.together) for found in groups.values()):
            a.flag("split_context", case=n)


class Fidelity(Input):
    """比较同一文件的独立基准块和解析块，定位顺序、金额、否定词与原文差异。"""

    source: list[Block] = Rows
    parsed: list[Block] = Field(max_length=2000)
    boundaries: list[BoundaryCase] = Field(default_factory=list, max_length=500)

    def run(self):
        a = Audit()
        expected = index(self.source)
        actual = index(self.parsed)
        matched = 0
        previous = 0
        for i, s in enumerate(self.source, 1):
            j = actual.get(s.id)
            if not j:
                a.flag("lost_block", source=i)
                continue
            if j < previous:
                a.flag("reordered", source=i, parsed=j)
            previous = max(previous, j)
            t = self.parsed[j - 1]
            if s.kind != t.kind:
                a.flag("kind_changed", source=i, parsed=j)
            left, right = (b.text.replace("\r\n", "\n") for b in (s, t))
            if left == right:
                matched += int(s.kind == t.kind)
                continue
            for code, pattern in (
                ("number_changed", r"[-+−]?[¥￥$€]?\d[\d,]*(?:\.\d+)?%?"),
                ("negation_changed", r"不得|禁止|严禁|不|无|未|否|非|\b(?:never|not|no|mustn't)\b"),
            ):
                if re.findall(pattern, left, re.I) != re.findall(pattern, right, re.I):
                    a.flag(code, source=i, parsed=j)
            a.flag(s.kind + "_changed", source=i, parsed=j)
        for key, j in actual.items():
            if key not in expected:
                a.flag("extra_block", parsed=j)
        passed = 0
        for n, case in enumerate(self.boundaries, 1):
            before = a.total
            case.check(a, n)
            passed += int(before == a.total)
        return a.report(
            sourceBlocks=len(expected),
            exactBlocks=matched,
            exactRate=matched / len(expected),
            boundaryCases=len(self.boundaries),
            boundaryPassRate=passed / len(self.boundaries) if self.boundaries else None,
        )


class Span(Input):
    id: Key
    parent: Key | None = None
    startUs: int = Field(ge=0, le=2**53 - 1)
    durationUs: Positive
    error: bool


class Trace(Input):
    """诊断单条完整同步链路，按子区间并集扣除并行等待，输出自身耗时最高的节点。"""

    spans: list[Span] = Rows
    budgetUs: Positive

    def run(self):
        a = Audit()
        ids = index(self.spans)
        children = defaultdict(list)
        roots = []
        for i, s in enumerate(self.spans, 1):
            if s.error:
                a.flag("span_error", span=i)
            if s.parent is None:
                roots.append(i)
            elif s.parent not in ids:
                raise ValueError("orphan_span")
            else:
                children[ids[s.parent]].append(i)
        if len(roots) != 1:
            raise ValueError("missing_unique_root")
        stack = roots.copy()
        ranked = []
        while stack:
            i = stack.pop()
            s = self.spans[i - 1]
            stack.extend(children[i])
            end = s.startUs
            own = s.durationUs
            for child in sorted((self.spans[j - 1] for j in children[i]), key=lambda x: x.startUs):
                stop = child.startUs + child.durationUs
                if child.startUs < s.startUs or stop > s.startUs + s.durationUs:
                    raise ValueError("outside_parent")
                own -= max(0, stop - max(end, child.startUs))
                end = max(stop, end)
            ranked.append(dict(span=i, selfUs=own))
        if len(ranked) != len(ids):
            raise ValueError("cycle")
        duration = self.spans[roots[0] - 1].durationUs
        if duration > self.budgetUs:
            a.flag("latency_budget", span=roots[0])
        return a.report(durationUs=duration, topSelf=sorted(ranked, key=lambda x: -x["selfUs"])[:10])


class Probe(Input):
    subject: Key
    tenant: Key
    ownerTenant: Key
    document: Key
    action: Literal["read", "search", "write", "download"]
    expected: bool
    observed: bool
    afterRevoke: bool = False


class V1Resource(Input):
    """只取可信登记中的两个独立分量，禁止从历史授权键反推。"""

    kind: Literal["document", "department", "space"]
    tenant: str = Field(min_length=1, max_length=128)
    localId: str = Field(min_length=1, max_length=256, pattern=r"\S")


def invalid_identity(value: str) -> bool:
    """与知识服务同样拒绝首尾 Unicode 空白、ISO 控制字符和孤立代理码元，不改写原值。"""
    return value != value.strip() or re.search(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]", value) is not None


def check_v1_resources(rows, audit):
    # 资源类型属于 IAM 命名空间，同一对象的多次授权不能当作多个独立资源。
    identities = set()
    first = {}
    conflicts = set()
    invalid_tenants = invalid_departments = 0
    for i, row in enumerate(rows, 1):
        identity = (row.kind, row.tenant, row.localId)
        if identity in identities:
            raise ValueError("duplicate_id")
        identities.add(identity)
        if "_" in row.tenant or invalid_identity(row.tenant):
            audit.flag("invalid_tenant_prefix", resource=i)
            invalid_tenants += 1
        if row.kind == "department" and invalid_identity(row.localId):
            audit.flag("invalid_department_id", resource=i)
            invalid_departments += 1
        legacy = (row.kind, row.tenant + "_" + row.localId)
        if legacy in first:
            audit.flag("ambiguous_resource", resource=i, first=first[legacy])
            conflicts.add(legacy)
        else:
            first[legacy] = i
    return identities, dict(
        resources=len(identities),
        invalidTenantPrefixes=invalid_tenants,
        invalidDepartmentIds=invalid_departments,
        ambiguousResourceKeys=len(conflicts),
    )


class Permission(Input):
    """核对授权、跨租户及撤权结果，或单独检查 v1 资源登记的租户前缀、部门编号与对象重名。"""

    model_config = ConfigDict(json_schema_extra={"anyOf": [{"required": ["probes"]}, {"required": ["v1Resources"]}]})
    probes: list[Probe] = Field(default_factory=list, min_length=1, max_length=2000)
    v1Resources: list[V1Resource] = Field(default_factory=list, min_length=1, max_length=2000)

    def run(self):
        a = Audit()
        if not self.probes and not self.v1Resources:
            raise ValueError("invalid_plan")
        identities, inventory = check_v1_resources(self.v1Resources, a) if self.v1Resources else (set(), {})
        seen = {}
        for i, p in enumerate(self.probes, 1):
            if identities and ("document", p.ownerTenant, p.document) not in identities:
                a.flag("resource_not_in_inventory", probe=i)
            key = (p.tenant, p.subject, p.ownerTenant, p.document, p.action, p.afterRevoke)
            if key in seen or (p.expected and (p.tenant != p.ownerTenant or p.afterRevoke)):
                raise ValueError("invalid_plan")
            seen[key] = (i, p)
            if p.observed != p.expected:
                code = "false_denial"
                if p.observed:
                    code = (
                        "cross_tenant"
                        if p.tenant != p.ownerTenant
                        else "stale_grant"
                        if p.afterRevoke
                        else "overgrant"
                    )
                a.flag(code, probe=i)
        verified = 0
        for key, (i, p) in seen.items():
            if not p.afterRevoke:
                continue
            prior = seen.get((*key[:-1], False))
            if not prior:
                a.flag("missing_baseline", probe=i)
            elif not prior[1].expected or not prior[1].observed:
                a.flag("unproven_grant", probe=i, baseline=prior[0])
            elif not p.observed:
                verified += 1
        if self.v1Resources:
            inventory.update(
                expectedAllows=sum(p.expected for p in self.probes),
                expectedDenials=sum(not p.expected for p in self.probes),
            )
        return a.report(
            **inventory,
            probes=len(seen),
            verifiedRevocations=verified,
            crossTenant=sum(p.tenant != p.ownerTenant for p in self.probes),
        )


class Round(Input):
    concurrency: Positive
    elapsedMs: float = Field(ge=0.000001, le=10**12)
    samplesMs: list[Annotated[float, Field(ge=0, le=10**12)]] = Field(max_length=50000)
    failures: Count


class Capacity(Input):
    """按每轮成功样本、失败数和真实窗口评估 P95、P99、吞吐、基线回退及稳定并发。"""

    rounds: list[Round] = Field(min_length=1, max_length=100)
    p95LimitMs: Positive
    minRounds: Positive
    minRequests: Positive
    baselineMs: dict[Key, Positive] = Field(default_factory=dict)
    regressionPercent: Count = 10

    def run(self):
        a = Audit()
        levels = Counter()
        bad = set()
        reports = []
        for i, r in enumerate(self.rounds, 1):
            levels[r.concurrency] += 1
            before = a.total
            times = sorted(r.samplesMs)
            if not times or len(times) + r.failures < max(self.minRequests, r.concurrency):
                a.flag("insufficient_samples", round=i)
            if r.failures:
                a.flag("failed_requests", round=i)
            if times and times[-1] > r.elapsedMs:
                raise ValueError("impossible_duration")
            p95 = times[math.ceil(len(times) * 0.95) - 1] if times else None
            if p95 is not None and p95 > self.p95LimitMs:
                a.flag("p95_exceeded", round=i)
            if self.baselineMs:
                baseline = self.baselineMs.get(str(r.concurrency))
                if baseline is None:
                    a.flag("baseline_missing", round=i)
                elif p95 is not None and p95 * 100 > baseline * (100 + self.regressionPercent):
                    a.flag("regression", round=i)
            reports.append(
                dict(
                    concurrency=r.concurrency,
                    p95Ms=p95,
                    p99Ms=times[math.ceil(len(times) * 0.99) - 1] if times else None,
                    successRps=round(1000 * len(times) / r.elapsedMs, 3),
                    failures=r.failures,
                )
            )
            if a.total > before:
                bad.add(r.concurrency)
        stable = None
        for level in sorted(levels):
            if levels[level] < self.minRounds:
                a.flag("short_window", concurrency=level)
                bad.add(level)
            if not bad or level < min(bad):
                stable = level
        return a.report(rounds=reports, highestPassingPrefix=stable)


def jaeger(payload, budget):
    """从离线 Jaeger 查询结果提取一个完整同步树，丢弃原始属性和进程信息。"""
    if payload.get("errors") or len(payload["data"]) != 1:
        raise ValueError("trace_count")
    trace = payload["data"][0]
    spans = []
    for raw in trace["spans"]:
        refs = raw.get("references", [])
        if (
            raw["traceID"] != trace["traceID"]
            or len(refs) > 1
            or any(r["traceID"] != trace["traceID"] or r["refType"] != "CHILD_OF" for r in refs)
        ):
            raise ValueError("ambiguous_trace")
        failed = any(
            (t["key"] == "error" and str(t["value"]).lower() == "true")
            or (t["key"] == "otel.status_code" and str(t["value"]).upper() == "ERROR")
            or (t["key"] in {"http.status_code", "http.response.status_code"} and int(t["value"]) >= 500)
            for t in raw.get("tags", [])
        )
        spans.append(
            dict(
                id=raw["spanID"],
                parent=refs[0]["spanID"] if refs else None,
                startUs=raw["startTime"],
                durationUs=raw["duration"],
                error=failed,
            )
        )
    return dict(spans=spans, budgetUs=budget)
