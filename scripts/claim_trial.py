"""只读四臂重放。模型只接收问题和同一证据包，独立金标仅供计分。"""
from collections import Counter, defaultdict
import math

from inference_review import ratio
from v9_evaluation import array, digest, fields, integer, require, token


def facts(mapping):
    require(type(mapping) is dict and 0 < len(mapping) <= 64)
    for key, value in mapping.items():
        token(key)
        token(value)
    return mapping


def check_claims(answer, checks, evidence):
    """一条主张只能裁决一次。支持与反驳都必须落在授权证据的具体字段。"""
    require(type(checks) is dict and checks.keys() == answer.keys())
    for key, check in checks.items():
        fields(check, "verdict refs")
        verdict = check["verdict"]
        require(verdict in ("SUPPORTED","CONTRADICTED","INSUFFICIENT"))
        refs = array(check["refs"],64,int(verdict!="INSUFFICIENT"))
        require(len(refs)==len(set(refs)))
        for ref in refs:
            require(token(ref) in evidence and key in evidence[ref])
            if verdict!="INSUFFICIENT":
                require((answer[key]==evidence[ref][key]) == (verdict=="SUPPORTED"))
    return all(c["verdict"]=="SUPPORTED" for c in checks.values())


def run_arm(arm, case, calls, plan, seen):
    """按状态取下一条回执。未知、失败、超期、无额外纠错机会均结束。"""
    allowed = {"A":1,"B":1,"C":2,"D":4}[arm]
    array(calls,allowed)
    evidence, rules = case["evidence"], case["rules"]
    base = dict(question=case["question"], evidence=evidence, initial=case["initial"])
    payload = base
    elapsed, cost = plan["retrievalMs"], plan["retrievalNano"]
    accepted = supported = False
    answer = None
    state = "MANUAL"
    history = []
    for i, call in enumerate(calls):
        require(elapsed < plan["deadlineMs"] and state=="MANUAL")
        fields(call, "request model inputDigest output state ms nano writes")
        require(token(call["request"]) not in seen and integer(call["writes"])==0)
        seen.add(call["request"])
        verify = i%2 == 1
        model = "verifier" if verify else "generator"
        require(call["model"]==plan[model] and call["inputDigest"]==digest(payload))
        cost += integer(call["nano"],0,plan[model+"Nano"])
        elapsed += integer(call["ms"])
        require(call["state"] in ("DONE","FAILED","UNKNOWN"))
        if call["state"]!="DONE":
            require(call["output"] is None)
            state=call["state"]
        elif elapsed > plan["deadlineMs"]:
            state="TIMEOUT"
        elif not verify:
            answer = facts(call["output"])
            require(answer.keys()==case["gold"].keys())
            supported = False
            rule_ok = all(answer[k]==v for k,v in rules.items())
            payload = dict(base, claims=answer)
            if arm in ("A","B"):
                accepted = arm=="A" or rule_ok
                state = "PASS" if accepted else "RULE"
        else:
            checks = call["output"]
            supported = check_claims(answer,checks,evidence)
            wrong = [key for key,c in checks.items()
                     if c["verdict"]=="SUPPORTED" and answer[key]!=case["gold"][key]]
            history.append(dict(round=i//2+1, answer=digest(answer), checks=checks, wrongSupported=wrong))
            accepted = supported and rule_ok
            if accepted:
                state="PASS"
            elif i==3 or arm=="C":
                state="DISPUTED"
            else:
                payload = dict(base, previous=answer, checks=checks, ruleConflict=not rule_ok)
        if state=="MANUAL" and elapsed>=plan["deadlineMs"]:
            state="TIMEOUT"
    require(state!="MANUAL")
    # 不把无结果计成错误生成。重放不向业务交付，即使两模型一致也要独立核对。
    correct = None if answer is None else answer==case["gold"]
    return dict(state=state, accepted=accepted, correct=correct, supported=supported, nano=cost,
                elapsedMs=elapsed, checks=history, calls=len(calls))


def trial(data, plan):
    fields(plan, "generator verifier generatorFamily verifierFamily generatorNano verifierNano "
                 "retrievalNano retrievalMs deadlineMs caseBudgetNano totalBudgetNano valueNano cases")
    fields(data,"planDigest rows")
    require(data["planDigest"]==digest(plan))
    require(token(plan["generator"])!=token(plan["verifier"]))
    for key in ("generatorFamily","verifierFamily"):
        token(plan[key])
    g,v,r = [integer(plan[k]) for k in ("generatorNano","verifierNano","retrievalNano")]
    require(integer(plan["retrievalMs"])<integer(plan["deadlineMs"],1))
    cases, rows = plan["cases"], data["rows"]
    require(type(cases) is dict and type(rows) is dict and 0<len(cases)<=5000 and cases.keys()==rows.keys())
    # 四臂整体预留，避免先启动廉价臂后因预算不足丢失对照。
    reserve = 5*g+3*v+4*r
    require(reserve<=integer(plan["caseBudgetNano"]) and reserve*len(cases)<=integer(plan["totalBudgetNano"]))
    seen, reports = set(), {}
    stats = {arm:Counter() for arm in "ABCD"}
    sizes, paired, mistakes = Counter(), Counter(), defaultdict(Counter)
    for name,case in cases.items():
        token(name)
        fields(case,"question initial source family risk gold rules evidence")
        for key in ("question","initial","source","family"):
            token(case[key])
        require(case["risk"] in ("LOW","CRITICAL"))
        require(facts(case["rules"]).keys() <= facts(case["gold"]).keys())
        require(type(case["evidence"]) is dict and 0<len(case["evidence"])<=64)
        for ref, values in case["evidence"].items():
            token(ref)
            facts(values)
        fields(rows[name],"A B C D")
        results = reports[name] = {}
        for arm, counts in stats.items():
            out = results[arm] = run_arm(arm,case,rows[name][arm],plan,seen)
            correct, accepted = out["correct"], out["accepted"]
            counts["nano"] += out["nano"]
            counts["accepted"] += accepted
            counts["solved"] += int(correct is True and accepted)
            counts["incorrect"] += int(correct is False)
            counts["correct"] += int(correct is True)
            counts["falseReject"] += int(correct is True and not accepted)
            counts["falseAccept"] += int(correct is False and accepted)
            counts["critical"] += int(case["risk"]=="CRITICAL" and correct is False and accepted)
            counts["incomplete"] += int(out["state"] in ("TIMEOUT","FAILED","UNKNOWN"))
            if any(h["wrongSupported"] for h in out["checks"]):
                mistakes[case["source"]][arm] += 1
                counts["wrongSupported"] += 1
        before,after = [bool(results[a]["correct"] and results[a]["accepted"]) for a in "BD"]
        sizes[case["family"]] += 1
        paired["rescued"] += int(after and not before)
        paired["regressed"] += int(before and not after)
    for c in stats.values():
        c["falseAcceptanceRate"]=ratio(c["falseAccept"],c["incorrect"])
        c["errorAmongAccepted"]=ratio(c["falseAccept"],c["accepted"])
        c["falseRejectionRate"]=ratio(c["falseReject"],c["correct"])
    gain = paired["rescued"]-paired["regressed"]
    extra = stats["D"]["nano"]-stats["B"]["nano"]
    n = len(cases)
    radius = math.sqrt(2*math.log(40)*sum(x*x for x in sizes.values()))/n
    lower = max(-1,gain/n-radius)
    value = integer(plan["valueNano"])
    ok = (gain>0 and lower>0 and extra<=gain*value and not mistakes
          and not any(c["critical"] or c["incomplete"] for c in stats.values()))
    return dict(decision="REVIEW" if ok else "HOLD", mode="REPLAY_ONLY", reservedNano=str(reserve*n),
                generatorFamily=plan["generatorFamily"],verifierFamily=plan["verifierFamily"],
                wrongSupported=mistakes, arms=stats, paired=paired, gain=gain,
                interval95=[lower,min(1,gain/n+radius)],extraNanoPerGain=ratio(extra,gain) if gain>0 else None,
                cases=reports)
