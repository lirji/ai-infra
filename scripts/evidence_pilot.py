"""离线复核已经授权的售后证据和页面候选。无模型、向量库或网络访问。"""
from collections import defaultdict
from fractions import Fraction
import math
import re

from business_gate import require

REQUIRED = {"REFUND_CHANNEL": ("channel",),
            "RETURN_ELIGIBILITY": ("category", "deadline", "opened_exception"),
            "REFUND_AMOUNT": ("amount", "unit", "exception")}


def decide(query, search, current):
    """调用方提供读取视图和权威复核函数，任一源失效均不向下游传证据。"""
    intent = query["intent"]
    fields = REQUIRED[intent]
    view = query["view"]
    budget = query["tokenBudget"]
    limit = query["maxCandidates"]
    require(type(limit) is int and 0 < limit <= 100 and type(budget) is int and budget > 0, "无效预算")
    facts, groups, seen = {}, [], {}
    attempt = 0
    scope = query.get("scope")

    def result(action, reason):
        deny = action == "DENY"
        return dict(schema="evidence-decision/1", intent=intent, action=action, reason=reason,
                    required=list(fields), supported=[] if deny else sorted(facts),
                    missing=[] if deny else [f for f in fields if f not in facts],
                    attempt=attempt, evidenceGroups=groups if action=="ANSWER" else [])

    try:
        if current() != view or not view:
            return result("DENY", "UNAVAILABLE")
        if query["missingUserFacts"]:
            return result("CLARIFY", "USER_FACT_REQUIRED")
        for attempt in range(2):
            if query["remainingMs"]() <= 0 or budget <= 0 or limit <= 0:
                return result("NO_ANSWER", "BUDGET")
            missing = [f for f in fields if f not in facts]
            hits = search(view, tuple(missing), limit, budget)
            if current() != view:
                return result("DENY", "UNAVAILABLE")
            if len(hits) > limit:
                return result("NO_ANSWER", "BUDGET")
            limit -= len(hits)
            for hit in hits:
                if hit["view"] != view or hit["allowed"] is not True:
                    return result("DENY", "UNAVAILABLE")
                if hit["degraded"] or hit["verified"] is not True:
                    return result("NO_ANSWER", "SOURCE_INCOMPLETE")
                if type(hit["tokens"]) is not int or hit["tokens"] <= 0 or hit["tokens"] > budget:
                    return result("NO_ANSWER", "BUDGET")
                budget -= hit["tokens"]
                if hit["policyVersion"] != query["policyVersion"]:
                    continue
                # 已标注适用范围时，缺少标注或跨品类的片段不能互补。
                if scope is None and not seen:
                    scope = hit.get("scope")
                if hit.get("scope") != scope:
                    continue
                group = hit["group"]
                if group in seen and seen[group] != hit["facts"]:
                    return result("HANDOFF", "CONFLICT")
                seen[group] = hit["facts"]
                for key, value in hit["facts"].items():
                    if key not in fields or not isinstance(value,str) or not value.strip():
                        continue
                    if key in facts and facts[key] != value:
                        return result("HANDOFF", "CONFLICT")
                    if key == "amount" and not re.fullmatch(r"(0|[1-9][0-9]*)([.][0-9]{1,2})?", value):
                        return result("NO_ANSWER", "INVALID_AMOUNT")
                    if key in ("amount","unit") and not all(hit["facts"].get(f) for f in ("amount","unit")):
                        continue
                    facts[key] = value
                    if group not in groups:
                        groups.append(group)
            if current() != view:
                return result("DENY", "UNAVAILABLE")
            if query["remainingMs"]() <= 0:
                return result("NO_ANSWER", "TIMEOUT")
            if len(facts) == len(fields):
                return result("ANSWER", "SUPPORTED")
        return result("NO_ANSWER", "INSUFFICIENT")
    except (TimeoutError, ConnectionError):
        return result("DENY", "UNAVAILABLE")


def box_area(box):
    x,y,r,b = box
    require(all(type(v) in (int,float) and math.isfinite(v) for v in box)
            and 0 <= x < r <= 1 and 0 <= y < b <= 1, "无效区域")
    return (r-x)*(b-y)


def overlap(left,right):
    """左上原点，页码、版本和方向的校验先于区域评分。"""
    common = max(0,min(left[2],right[2])-max(left[0],right[0]))*max(0,min(left[3],right[3])-max(left[1],right[1]))
    return common/(box_area(left)+box_area(right)-common)


def visual_ready(reviews):
    """按独立样本计数。同一评审的多次确认只算一人。"""
    confirmed = defaultdict(set)
    for r in reviews:
        if r["cause"]=="LAYOUT_LOSS" and r["reviewer"] and r["case"]:
            confirmed[r["case"]].add(r["reviewer"])
    return sum(len(v)>=2 for v in confirmed.values())>=30


def pages(text, visual, visible, reread):
    """按当前授权页集合先过滤、再融合。视觉取前五，原页只复核前二。"""
    scores = defaultdict(Fraction)
    for hits in (text,visual[:5]):
        used = set()
        for candidate in hits:
            key = tuple(candidate[k] for k in ("partition","doc","version","page"))
            if key in used or key not in visible:
                continue
            if type(key[-1]) is not int or key[-1]<1 or visible[key] != candidate["digest"]:
                continue
            used.add(key)
            scores[key] += Fraction(1,60+len(used))
    valid = []
    for key in sorted(scores,key=lambda k:-scores[k])[:2]:
        page = reread(key)
        if not page or page["allowed"] is not True or page["digest"]!=visible[key] or page["rotation"]!=0:
            continue
        if tuple(page[k] for k in ("partition","doc","version","page"))!=key:
            continue
        box_area(page["box"])
        valid.append(dict(pageKey=key,box=page["box"],digest=page["digest"]))
    return valid
