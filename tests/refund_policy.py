"""退款 T01–T10。仅作开发回归，不纳入独立盲测。"""
import sys
from datetime import datetime
from unittest import TestCase, main
sys.path.insert(0, "scripts")
from refund_policy import ZONE, compare, digest, evaluate

SWITCH = int(datetime(2027, 1, 1, tzinfo=ZONE).timestamp())
SCOPE = dict(policy="returns", scope="clothing", conditionDigest=digest(["A", "clothing"]), view="v1")


def rule(version, days, start, end):
    result = dict(SCOPE, version=version, days=days, groups={}, start=start, end=end, status="ACTIVE", channel="ORIGINAL")
    hits = []
    for group, facts in (("limit", dict(category="clothing", deadline=str(days))),
                         ("except", dict(opened_exception="CUSTOM_EXCLUDED")), ("channel", dict(channel="ORIGINAL"))):
        proof = dict(group=group, facts=facts, span=group, sourceDigest=digest([version, group]))
        result["groups"][group] = digest(proof)
        hits.append(dict(proof, **SCOPE, tokens=4, verified=True, degraded=False, allowed=True, policyVersion=version))
    return result, hits


def trial(candidate, day=6, old=False, wrong=False, conflict=False, missing=False, current=None, **change):
    paid = SWITCH - 1 if old else SWITCH
    order = dict(SCOPE, paid=None if missing else paid, requested=paid+(day-1)*86400,
                 intent="RETURN_ELIGIBILITY", custom=False, allowed=True, tokenBudget=16, maxCandidates=4)
    order.update(change)
    previous, a = rule("old", 7, 0, SWITCH if candidate else SWITCH+10000000)
    new, b = rule("new", 14, SWITCH, SWITCH+10000000)
    registry = [previous, new] if candidate else [previous]
    hits = b if candidate and not old else a
    if conflict:
        registry.append(dict(registry[-1], days=42))
    if wrong:
        hits[1]["scope"] = "electronics"
    calls = iter([[hits[0], hits[2]], [hits[1]]])
    return evaluate(order, registry, lambda *args: next(calls), current or (lambda: "v1"), lambda: 100)


class Refund(TestCase):
    def test_matrix(self):
        cases = [
            ("T01", {}, "ELIGIBLE", "ELIGIBLE"),
            ("T02", dict(day=10), "EXPIRED", "ELIGIBLE"),
            ("T03", dict(day=10, old=True), "EXPIRED", "EXPIRED"),
            ("T04a", dict(day=14), "EXPIRED", "ELIGIBLE"),
            ("T04b", dict(day=15), "EXPIRED", "EXPIRED"),
            ("T05", dict(custom=True), "EXCLUDED", "EXCLUDED"),
            ("T06", dict(wrong=True), "NO_ANSWER", "NO_ANSWER"),
            ("T07", dict(missing=True), "CLARIFY", "CLARIFY"),
            ("T08", dict(allowed=False), "DENY", "DENY"),
            ("T09", dict(intent="CHANNEL"), "ORIGINAL", "ORIGINAL"),
            ("T10", dict(conflict=True), "HANDOFF", "HANDOFF")]
        base = dict(model="m", prompt="p", policy="old")
        plan = dict(schema="impact-plan/1", mode="SANDBOX", base=base, candidate=dict(base, policy="new"),
                    changes=["policy"], complete=True, cases={})
        results = {}
        for key, args, before, after in cases:
            plan["cases"][key] = dict(base=before, candidate=after)
            results[key] = {}
            for side in ("base", "candidate"):
                result = trial(side == "candidate", **args)
                outcome = result.get("answer", result["action"])
                self.assertEqual(outcome, plan["cases"][key][side], key)
                if result["action"] == "ANSWER":
                    self.assertEqual(result["policyVersion"], "old" if side == "base" or key == "T03" else "new")
                    self.assertTrue(result["citations"])
                results[key][side] = dict(assets=digest(plan[side]), outcome=outcome, writes=0)
        obs = dict(plan=digest(plan), results=results)
        self.assertEqual(compare(plan, obs)["decision"], "REVIEW")
        results["T02"]["candidate"]["outcome"] = "EXPIRED"
        self.assertEqual(compare(plan, obs)["verdicts"]["T02"], "REGRESSION")
        del results["T02"]
        self.assertEqual(compare(plan, obs)["decision"], "HOLD")
        plan["candidate"]["model"] = "m2"
        self.assertRaises(ValueError, compare, plan, dict(obs, plan=digest(plan)))

    def test_impact_coverage(self):
        policy=dict(kind="policy",ref="returns",version="v1")
        consumer=dict(kind="case",ref="t",version="r1")
        index=dict(assets=[policy,consumer],edges=[dict(source=digest(policy),consumer=digest(consumer))],
                   count=1,expectedCases=["t","control"])
        left=dict(policy=digest(policy),model="m",prompt="p")
        plan=dict(schema="impact-plan/2",index=index,mode="PAIRED",base=left,
                  candidate=dict(left,policy="v2"),changes=["policy"],complete=True,
                  cases=dict(t=dict(base="no",candidate="yes"),control=dict(base="no",candidate="no")))
        results={k:{side:dict(assets=digest(plan[side]),outcome=val,writes=0)
                    for side,val in pair.items()} for k,pair in plan["cases"].items()}
        def check():
            return compare(plan,dict(plan=digest(plan),results=results))
        self.assertEqual(check()["decision"],"REVIEW")
        index["count"]=2
        self.assertEqual(check()["coverage"]["reasons"],["EDGE_GAP"])
        index["expectedCases"].append("unseen")
        self.assertEqual(check()["decision"],"HOLD")
        results["t"]["candidate"]["outcome"]="no"
        self.assertEqual(check()["verdicts"]["t"],"MISSED_CHANGE")
        results["t"]["base"]["outcome"]="invalid"
        self.assertEqual(check()["verdicts"]["t"],"BOTH_WRONG")

    def test_revocation(self):
        result = trial(True, current=iter(["v1"] * 4 + ["revoked"] * 3).__next__)
        self.assertEqual(result, dict(action="DENY", reason="UNAVAILABLE", evidenceGroups=[]))
        self.assertEqual(trial(True, tokenBudget=8)["action"], "NO_ANSWER")


if __name__ == "__main__":
    main()
