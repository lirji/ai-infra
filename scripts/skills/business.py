"""企业业务核验。规则使用显式业务键，文本语义由独立标注提供。"""

from collections import defaultdict, deque
from datetime import date
from decimal import Decimal, localcontext
from typing import Literal

from pydantic import Field

from .core import Audit, Count, Currency, Input, Key, Money, Positive, Rows, index


class Rule(Input):
    id: Key
    topic: Key
    scope: Key
    version: Key
    start: Key
    end: Key | None = None
    decision: Key


class Policy(Input):
    """识别同主题同范围制度在有效期内的不同结论，定位冲突起止日期。"""

    rules: list[Rule] = Field(min_length=1, max_length=500)

    def run(self):
        index(self.rules)
        a = Audit()
        groups = defaultdict(list)
        for i, r in enumerate(self.rules, 1):
            start = date.fromisoformat(r.start)
            end = date.fromisoformat(r.end) if r.end else date.max
            if start > end:
                raise ValueError("inverted_interval")
            group = groups[r.topic, r.scope]
            for j, left, right, decision in group:
                if max(left, start) <= min(right, end) and r.decision != decision:
                    a.flag(
                        "conflict",
                        rules=[j, i],
                        start=max(left, start).isoformat(),
                        end=min(right, end).isoformat() if min(right, end) != date.max else None,
                    )
            group.append((i, start, end, r.decision))
        return a.report(groups=len(groups), rules=len(self.rules))


class Order(Input):
    id: Key
    supplier: Key
    sku: Key
    unit: Key
    quantity: Positive
    unitPrice: Money
    currency: Currency


class Receipt(Input):
    id: Key
    line: Key
    supplier: Key
    sku: Key
    unit: Key
    quantity: Positive


class Invoice(Receipt):
    currency: Currency
    amount: Money


class Procurement(Input):
    """按采购行核对供应商、物料、单位、累计验收、累计开票及未税金额。"""

    orders: list[Order] = Rows
    receipts: list[Receipt] = Field(max_length=2000)
    invoices: list[Invoice] = Field(max_length=2000)
    tolerance: Money = "0"

    def run(self):
        a = Audit()
        lines = index(self.orders)
        totals = defaultdict(int)
        with localcontext() as ctx:
            ctx.prec = 48
            for kind, rows in (("receipt", self.receipts), ("invoice", self.invoices)):
                seen = set()
                for j, r in enumerate(rows, 1):
                    if r.id in seen:
                        a.flag("duplicate_" + kind, row=j)
                        continue
                    seen.add(r.id)
                    i = lines.get(r.line)
                    if not i:
                        a.flag("orphan_" + kind, row=j)
                        continue
                    order = self.orders[i - 1]
                    if (r.supplier, r.sku, r.unit) != (order.supplier, order.sku, order.unit):
                        a.flag(kind + "_identity", order=i, row=j)
                        continue
                    if isinstance(r, Invoice):
                        if r.currency != order.currency:
                            a.flag("currency_mismatch", order=i, row=j)
                            continue
                        if abs(Decimal(r.amount) - r.quantity * Decimal(order.unitPrice)) > Decimal(
                            self.tolerance
                        ):
                            a.flag("amount_mismatch", order=i, row=j)
                    totals[kind, i] += r.quantity
            balances = []
            for i, o in enumerate(self.orders, 1):
                received, billed = totals["receipt", i], totals["invoice", i]
                if received != o.quantity:
                    a.flag("over_received" if received > o.quantity else "pending_receipt", order=i)
                if billed != received:
                    a.flag("over_billed" if billed > received else "pending_invoice", order=i)
                balances.append(
                    dict(order=i, openDelivery=o.quantity - received, openInvoice=received - billed)
                )
        return a.report(balances=balances)


class Requirement(Input):
    id: Key
    mandatory: bool
    points: list[Key] = Field(min_length=1, max_length=100)


class Response(Input):
    requirement: Key
    point: Key
    document: Key
    page: Positive
    verdict: Literal["meets", "partial", "deviation"]


class Bid(Input):
    """按招标条款及子项生成响应矩阵，识别缺项、偏离及证据冲突。"""

    requirements: list[Requirement] = Field(min_length=1, max_length=500)
    responses: list[Response] = Field(max_length=5000)

    def run(self):
        a = Audit()
        refs = index(self.requirements)
        hits = defaultdict(list)
        for j, r in enumerate(self.responses, 1):
            if r.requirement not in refs or r.point not in self.requirements[refs[r.requirement] - 1].points:
                a.flag("unmapped_response", response=j)
                continue
            hits[r.requirement, r.point].append(j)
        matrix = []
        blocked = 0
        for i, req in enumerate(self.requirements, 1):
            if len(set(req.points)) != len(req.points):
                raise ValueError("duplicate_point")
            passed = True
            points = []
            for k, key in enumerate(req.points, 1):
                rows = hits[req.id, key]
                values = {self.responses[j - 1].verdict for j in rows}
                state = "conflict" if len(values) > 1 else next(iter(values), "missing")
                if state != "meets":
                    passed = False
                    a.flag(state, requirement=i, point=k, mandatory=req.mandatory)
                points.append(dict(state=state, responses=rows))
            blocked += int(req.mandatory and not passed)
            matrix.append(dict(requirement=i, points=points))
        return a.report(matrix=matrix, mandatoryBlocked=blocked)


class Lot(Input):
    id: Key
    parents: list[Key] = Field(max_length=100)
    shipped: bool


class Defect(Input):
    id: Key
    lot: Key
    disposition: Literal["open", "contained", "verified"]
    verification: Key | None = None


class Quality(Input):
    """沿批次谱系回溯共同来源、向下追踪受影响批次，检查出货及纠正措施证据。"""

    lots: list[Lot] = Rows
    defects: list[Defect] = Rows

    def run(self):
        ids = index(self.lots)
        index(self.defects)
        a = Audit()
        children = defaultdict(list)
        remaining = {}
        for i, lot in enumerate(self.lots, 1):
            if len(set(lot.parents)) != len(lot.parents):
                raise ValueError("duplicate_parent")
            remaining[i] = len(lot.parents)
            for p in lot.parents:
                if p not in ids:
                    raise ValueError("unknown_parent")
                children[ids[p]].append(i)
        # 先校验全图，再按拓扑序传播可达性，避免菱形谱系重复计算。
        queue = deque(i for i, n in remaining.items() if n == 0)
        order = []
        while queue:
            i = queue.popleft()
            order.append(i)
            for j in children[i]:
                remaining[j] -= 1
                if not remaining[j]:
                    queue.append(j)
        if len(order) != len(ids):
            raise ValueError("cycle")
        impacted = set()
        for j, d in enumerate(self.defects, 1):
            if d.lot not in ids:
                raise ValueError("unknown_lot")
            impacted.add(ids[d.lot])
            if d.disposition != "verified" or not d.verification:
                a.flag("unverified_action", defect=j)
        upstream = impacted.copy()
        for i in reversed(order):
            if i in upstream:
                upstream.update(ids[k] for k in self.lots[i - 1].parents)
        for i in order:
            if i in impacted:
                impacted.update(children[i])
                if self.lots[i - 1].shipped:
                    a.flag("shipped_exposure", lot=i)
        return a.report(upstream=sorted(upstream), potentiallyAffected=sorted(impacted))


class Ticket(Input):
    id: Key
    topic: Key
    resolved: bool
    evidenceFound: bool
    escalated: bool
    severity: Literal[1, 2, 3, 4]


class Gap(Input):
    """从已归类工单区分缺文档、未解决和升级，按严重度加权排列知识补齐顺序。"""

    tickets: list[Ticket] = Rows

    def run(self):
        index(self.tickets)
        a = Audit()
        groups = defaultdict(list)
        for i, t in enumerate(self.tickets, 1):
            groups[t.topic].append(i)
        backlog = []
        for rows in groups.values():
            missing = open_count = escalated = score = 0
            sources = []
            for i in rows:
                t = self.tickets[i - 1]
                missing += int(not t.evidenceFound)
                open_count += int(not t.resolved)
                escalated += int(t.escalated)
                weight = 2 * (not t.evidenceFound) + 2 * (not t.resolved) + t.escalated
                if weight:
                    score += weight * t.severity
                    sources.append(i)
            if score:
                backlog.append(
                    dict(
                        rows=sources,
                        volume=len(rows),
                        missing=missing,
                        unresolved=open_count,
                        escalated=escalated,
                        score=score,
                    )
                )
        backlog.sort(key=lambda x: -x["score"])
        for j in range(len(backlog)):
            a.flag("knowledge_gap", priority=j + 1)
        return a.report(topics=len(groups), backlog=backlog)


class Task(Input):
    id: Key
    solved: bool


class Charge(Input):
    id: Key
    task: Key
    currency: Currency
    amount: Money
    inputTokens: Count
    outputTokens: Count
    retry: bool


class Cost(Input):
    """按独立任务归集推理费用，分离重试及未解决任务开销，检查单个解决任务预算。"""

    tasks: list[Task] = Rows
    charges: list[Charge] = Rows
    currency: Currency
    budgetPerSolved: Money

    def run(self):
        a = Audit()
        ids = index(self.tasks)
        index(self.charges)
        with localcontext() as ctx:
            ctx.prec = 48
            sums = defaultdict(Decimal)
            retries = Decimal(0)
            tokens = 0
            for c in self.charges:
                if c.currency != self.currency or c.task not in ids:
                    raise ValueError("ledger_mismatch")
                sums[c.task] += Decimal(c.amount)
                tokens += c.inputTokens + c.outputTokens
                if c.retry:
                    retries += Decimal(c.amount)
            if len(sums) != len(ids):
                raise ValueError("missing_charge")
            solved = sum(t.solved for t in self.tasks)
            total = sum(sums.values())
            wasted = sum((sums[t.id] for t in self.tasks if not t.solved), Decimal(0))
            if not solved:
                a.flag("no_resolution")
            elif total > Decimal(self.budgetPerSolved) * solved:
                a.flag("budget_exceeded")
            return a.report(
                tasks=len(ids),
                solved=solved,
                tokens=tokens,
                total=format(total, "f"),
                unresolved=format(wasted, "f"),
                retry=format(retries, "f"),
                perSolved=format(total / solved, ".9f") if solved else None,
            )
