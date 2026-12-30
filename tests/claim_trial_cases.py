"""冻结逐条主张与独立真值，重放四臂及失败分支。"""
import sys
import unittest
sys.path.insert(0,"scripts")
from expansion_review import analyze,digest


def sample(n=20, shared=False):
    cases, rows = {}, {}
    plan = dict(generator="g", verifier="v", generatorFamily="f", verifierFamily="h",
                generatorNano=3, verifierNano=2, retrievalNano=1, retrievalMs=1, deadlineMs=10,
                caseBudgetNano=25, totalBudgetNano=n*25, valueNano=8, cases=cases)
    for i in range(n):
        name=str(i)
        good = dict(amount="80",policy="valid")
        wrong = dict(amount="90",policy="invalid")
        evidence = dict(doc=wrong if shared else good)
        case = cases[name] = dict(question="q"+name, initial="read", source="policy", family=name,
                                risk="LOW", gold=good, rules=dict(amount="90" if shared else "80"), evidence=evidence)
        base = dict(question=case["question"], initial="read", evidence=evidence)
        def check(verdict):
            return {k:dict(verdict=verdict,refs=["doc"]) for k in good}
        verdict=check("SUPPORTED" if shared else "CONTRADICTED")
        rows[name]={}
        for arm in "ABCD":
            calls=rows[name][arm]=[]
            def add(model, payload, answer):
                calls.append(dict(request=name+arm+str(len(calls)), model=model,inputDigest=digest(payload),
                                  output=answer, state="DONE", ms=1,nano=3 if model=="g" else 2,writes=0))
            add("g",base,wrong.copy())
            if arm in "CD":
                add("v",dict(base,claims=wrong),verdict)
            if arm=="D" and not shared:
                add("g",dict(base,previous=wrong,checks=verdict,ruleConflict=True),good.copy())
                add("v",dict(base,claims=good),check("SUPPORTED"))
    return plan, rows


def check(plan,rows):
    return analyze("claim-trial",dict(planDigest=digest(plan),rows=rows),dict(verificationPlan=plan),1)


class Trial(unittest.TestCase):
    def test_sandbox(self):
        from claim_sandbox import execute
        from unittest.mock import patch
        plan,_=sample(1)
        plan.update(generator="local-extract/1",verifier="local-source/1")
        plan["cases"]["0"]["evidence"]["draft"]=dict(amount="90",policy="invalid")
        spec=dict(order=["draft","doc"],trusted=["doc"],fields=["amount","policy"])
        grant=dict(verificationPlan=plan,expires=20)
        def run():
            data=dict(planDigest=digest(plan),inputs={"0":spec})
            return execute(data,lambda:grant,lambda:1)
        result=run()
        self.assertEqual(result["decision"],"HOLD")
        self.assertEqual(result["writes"],0)
        reports=result["cases"]["0"]
        self.assertEqual([reports[a]["calls"] for a in "ABCD"],[1,1,2,4])
        self.assertEqual([reports[a]["state"] for a in "ABCD"],["PASS","RULE","DISPUTED","PASS"])
        self.assertEqual(result["reservedNano"],"25")
        spec["trusted"].append("draft")
        self.assertEqual(run()["cases"]["0"]["D"]["state"],"DISPUTED")
        spec["trusted"].pop()
        plan["deadlineMs"]=2
        self.assertEqual(run()["cases"]["0"]["D"]["state"],"TIMEOUT")
        plan["deadlineMs"]=10
        data=dict(planDigest=digest(plan),inputs={"0":spec})
        self.assertRaises(PermissionError,execute,data,iter([grant,grant,{}]).__next__,lambda:1)
        with patch("claim_sandbox.extract",side_effect=AssertionError):
            plan["caseBudgetNano"]=24
            self.assertRaises(ValueError,run)
            plan["caseBudgetNano"]=25
            plan["cases"]["0"]["risk"]="CRITICAL"
            self.assertRaises(ValueError,run)

    def test_fixed_template(self):
        from claim_sandbox import execute
        from unittest.mock import patch
        plan,_=sample(2)
        plan.update(generator="local-extract/1",verifier="local-source/1")
        grant=dict(verificationPlan=plan,expires=20)
        inputs={i:dict(fields=["amount","policy"],order=["doc"],trusted=["doc"]) for i in plan["cases"]}
        data=dict(planDigest=digest(plan),inputs=inputs)
        inputs["1"]["fields"].reverse()
        with patch("claim_sandbox.extract",side_effect=AssertionError):
            self.assertRaises(ValueError,execute,data,lambda:grant,lambda:1)
        inputs["1"]["fields"].reverse()
        self.assertEqual(execute(data,lambda:grant,lambda:1)["decision"],"HOLD")

    def test_gain(self):
        p, rows=sample()
        result=check(p,rows)
        self.assertEqual((result["decision"],result["gain"],result["extraNanoPerGain"]),("REVIEW",20,"7"))
        self.assertEqual(result["cases"]["1"]["D"]["calls"],4)
        self.assertEqual(check(dict(p,valueNano=6),rows)["decision"],"HOLD")
        for case in p["cases"].values():
            case["family"]="same"
        self.assertEqual(check(p,rows)["decision"],"HOLD")

    def test_common_error(self):
        p, rows=sample(1,True)
        p["cases"]["0"]["risk"]="CRITICAL"
        r=check(p,rows)
        self.assertEqual(r["wrongSupported"]["policy"]["D"],1)
        self.assertEqual(r["arms"]["C"]["critical"],1)
        self.assertEqual(r["arms"]["C"]["falseAcceptanceRate"],"1")
        self.assertEqual(r["decision"],"HOLD")
        p["cases"]["0"]["rules"]["amount"]="80"
        rows["0"]["D"]=rows["0"]["D"][:2]
        self.assertRaises(ValueError,check,p,rows)

    def test_partial_wrong_support_survives_correction(self):
        p,rows=sample()
        case=p["cases"]["0"]
        case["evidence"]["stale"]=dict(policy="invalid")
        base=dict(question=case["question"],initial=case["initial"],evidence=case["evidence"])
        for arm,calls in rows["0"].items():
            calls[0]["inputDigest"]=digest(base)
            if arm in "CD":
                calls[1]["inputDigest"]=digest(dict(base,claims=calls[0]["output"]))
                calls[1]["output"]["policy"]=dict(verdict="SUPPORTED",refs=["stale"])
            if arm=="D":
                calls[2]["inputDigest"]=digest(dict(base,previous=calls[0]["output"],checks=calls[1]["output"],ruleConflict=True))
                calls[3]["inputDigest"]=digest(dict(base,claims=calls[2]["output"]))
        r=check(p,rows)
        self.assertTrue(r["cases"]["0"]["D"]["correct"])
        self.assertEqual(r["cases"]["0"]["D"]["checks"][0]["wrongSupported"],["policy"])
        self.assertEqual(r["decision"],"HOLD")

    def test_fencing(self):
        for mutate in (lambda p,d:p.update(caseBudgetNano=24),lambda p,d:p.update(totalBudgetNano=24),
                       lambda p,d:d[1]["output"].pop("amount"),lambda p,d:d[2].update(writes=1),
                       lambda p,d:d[1]["output"]["policy"].update(refs=["outside"]),
                       lambda p,d:d[1]["output"]["policy"].update(verdict="SUPPORTED"),
                       lambda p,d:d[3].update(inputDigest=digest(p)),lambda p,d:d[1].update(request=d[0]["request"]),
                       lambda p,d:d.append(d[0]),lambda p,d:d[0].update(ms=11)):
            p,rows=sample(1)
            mutate(p,rows["0"]["D"])
            self.assertRaises(ValueError,check,p,rows)

    def test_stop(self):
        for reason in ("UNKNOWN","FAILED","TIMEOUT"):
            p,rows=sample()
            calls=rows["0"]["D"]
            if reason=="TIMEOUT":
                calls[1]["ms"]=11
            else:
                calls[1].update(output=None,state=reason)
            self.assertRaises(ValueError,check,p,rows)
            del calls[2:]
            r=check(p,rows)
            self.assertEqual(r["cases"]["0"]["D"]["state"],reason)
            self.assertEqual(r["decision"],"HOLD")


if __name__=="__main__":
    unittest.main()
