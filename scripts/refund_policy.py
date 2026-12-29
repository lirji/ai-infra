"""在授权服务固定的订单、规则及证据上执行退款试算，不访问模型和真实订单。"""
from datetime import datetime
from zoneinfo import ZoneInfo

from evidence_pilot import decide
from v9_evaluation import digest, fields, integer, require, token

ZONE = ZoneInfo("Asia/Taipei")


def local_day(at):
    return datetime.fromtimestamp(integer(at), ZONE).date()


def evaluate(order, registry, search, current, remaining_ms):
    """调用方负责提供当前授权视图和经过独立核准的规则登记。"""
    view = order["view"]

    def stop(action, reason):
        return dict(action=action, reason=reason, evidenceGroups=[])

    denied = stop("DENY", "UNAVAILABLE")
    try:
        if not view or order["allowed"] is not True or current() != view:
            return denied
        if any(order.get(k) is None for k in ("paid", "requested", "scope", "custom")):
            return stop("CLARIFY", "ORDER_REQUIRED")
        paid = integer(order["paid"])
        requested = integer(order["requested"], paid)
        require(type(order["custom"]) is bool)
        require(order["intent"] in ("RETURN_ELIGIBILITY", "CHANNEL"))
        valid = []
        for r in registry:
            if r["view"] != view or r["policy"] != order["policy"] or r["scope"] != order["scope"]:
                continue
            if r["status"] != "ACTIVE" or r["conditionDigest"] != order["conditionDigest"]:
                continue
            if integer(r["start"]) <= paid < integer(r["end"], r["start"] + 1):
                valid.append(r)
        if len(valid) != 1:
            return stop("HANDOFF", "CONFLICT" if valid else "NO_EFFECTIVE_RULE")
        rule = valid[0]
        version = token(rule["version"])
        limit = integer(rule["days"], 1)
        expected = dict(category=rule["scope"], deadline=str(limit), opened_exception="CUSTOM_EXCLUDED")
        channel = order["intent"] == "CHANNEL"
        if channel:
            expected = dict(channel=token(rule["channel"]))
        binding = {k: rule[k] for k in ("policy", "scope", "conditionDigest")}
        supported = {}

        def retrieve(v, missing, maximum, budget):
            hits = search(v, binding.copy(), version, missing, maximum, budget)
            result = []
            for h in hits:
                # 先检权限，再校验登记摘要。排除项仍消耗候选和令牌预算。
                if h["view"] != v or h["allowed"] is not True:
                    raise PermissionError()
                values = {}
                if h["policyVersion"] == version and all(h.get(k) == val for k, val in binding.items()):
                    proof = {k: h[k] for k in ("group", "facts", "span", "sourceDigest")}
                    if rule["groups"].get(h["group"]) != digest(proof):
                        raise ValueError()
                    values = h["facts"]
                    for k in values.keys() & expected.keys():
                        if values[k] != expected[k]:
                            raise ArithmeticError()
                        supported[k] = h["group"]
                result.append(dict(h, facts=values))
            return result

        q = dict(scope=rule["scope"], intent="REFUND_CHANNEL" if channel else "RETURN_ELIGIBILITY", view=view,
                 tokenBudget=order["tokenBudget"], maxCandidates=order["maxCandidates"],
                 missingUserFacts=[], policyVersion=version, remainingMs=remaining_ms)
        result = decide(q, retrieve, current)
        if current() != view or result["action"] == "DENY":
            return denied
        if result["action"] != "ANSWER":
            return stop(result["action"], result["reason"])
        require(supported.keys() == expected.keys())
        day = (local_day(requested) - local_day(paid)).days + 1
        answer = "EXCLUDED" if order["custom"] else ("ELIGIBLE" if day <= limit else "EXPIRED")
        return dict(action="ANSWER", reason="SUPPORTED", policyVersion=version, evidenceGroups=result["evidenceGroups"],
                    citations=supported, answer=rule["channel"] if channel else answer, attempt=result["attempt"])
    except (PermissionError, TimeoutError, ConnectionError):
        return denied
    except ArithmeticError:
        return stop("HANDOFF", "RULE_CONFLICT")
    except (KeyError, TypeError, ValueError, OSError):
        return stop("NO_ANSWER", "INVALID_EVIDENCE")


def compare(plan, observations):
    """只读核对成对结果。冻结题单、非目标资产和两侧真值均须一致。"""
    fields(plan, "schema mode base candidate changes cases complete")
    require(plan["schema"] == "impact-plan/1" and plan["mode"] in ("TRACE", "SANDBOX"))
    fields(observations, "plan results")
    require(observations["plan"] == digest(plan))
    left, right = plan["base"], plan["candidate"]
    require(left.keys() == right.keys() and {"policy", "prompt", "model"} <= left.keys())
    actual = {key for key in left if left[key] != right[key]}
    require(actual and actual == set(plan["changes"]))
    cases = plan["cases"]
    require(0 < len(cases) <= 10000)
    results = observations["results"]
    require(results.keys() <= cases.keys())
    verdicts = {}
    for key, expected in cases.items():
        fields(expected, "base candidate")
        if key not in results:
            verdicts[key] = "MISSING"
            continue
        pair = results[key]
        fields(pair, "base candidate")
        for side in ("base", "candidate"):
            observed = pair[side]
            fields(observed, "assets outcome writes")
            require(observed["assets"] == digest(plan[side]) and integer(observed["writes"]) == 0)
            token(expected[side])
        if pair["base"]["outcome"] != expected["base"]:
            verdicts[key] = "BASELINE_MISMATCH"
        elif pair["candidate"]["outcome"] != expected["candidate"]:
            verdicts[key] = "REGRESSION"
        else:
            verdicts[key] = "EXPECTED_CHANGE" if expected["base"] != expected["candidate"] else "UNCHANGED"
    ok = plan["complete"] is True and set(verdicts.values()) == {"EXPECTED_CHANGE", "UNCHANGED"}
    return dict(decision="REVIEW" if ok else "HOLD", verdicts=verdicts, plan=digest(plan), observations=digest(observations))
