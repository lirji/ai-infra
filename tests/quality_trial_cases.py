"""以冻结的合成保管清单、双侧观测与独立票据检查试验。"""
import sys
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,main
sys.path.insert(0,"scripts")
from blind_review import partition
from expansion_review import review
from quality_trial import review_trial
from quality_inference import infer
from v9_evaluation import canonical,digest

DESIGN=dict(weights={"common":10000},families=100,minCases=100,minEffective=90,
            powerBps=8000,alternativeBps=2000,seed=82)


def trial(n=100,change=None):
    policy=dict(revision="r1",blindAfter=10,maxFamily=4,retired=[])
    plan=dict(schema="quality-trial/1",policy=policy,samples=[],truth={},assets=dict(base="a",candidate="b"),
              budgetNano=4*n,maxSideNano=1,inference=deepcopy(DESIGN))
    for split in ("CALIBRATION","BLIND"):
        for i in range(n):
            key=split+str(i)
            plan["samples"].append(dict(id=key,questionRef="q"+key,answerRef="a"+key,split=split,
                 at=10 if split=="BLIND" else 2,origin="REAL",links=[key]))
            plan["truth"][key]=dict(layer="common",expected="ANSWER",critical=False,cause="PARSE",task=key)
    sealed,members=partition(plan["samples"],policy)
    registry=dict(seal=sealed["seal"],assignments=[],people={x:x for x in "abcd"},excluded=["d"])
    data=dict(plan=digest(plan),results={},ballots=[])
    for alias,(_,split,key) in members.items():
        pair=data["results"][alias]={}
        for side,asset in plan["assets"].items():
            row=pair[side]=dict(assets=asset,action="ANSWER",attempt=1,supported=True,retrieved=True,
                crossGroup=False,wrongVersion=False,cause="PARSE",recurrence=False,elapsedMs=1,nano=1,writes=0)
            if change and side=="candidate" and key=="BLIND0":
                row.update(change)
            ref=digest([data["plan"],alias,side,row])
            registry["assignments"].append(dict(resultRef=ref,reviewers=["a","b"],resolver="c"))
            failed=side=="base" and int(key[len(split):])%4==0
            for actor in "ab":
                data["ballots"].append(dict(seal=sealed["seal"],resultRef=ref,actor=actor,receipt=ref+actor,
                    stage="REVIEW",label="FAIL" if failed else "PASS"))
    return data,plan,registry


class Trial(TestCase):
    def test_review(self):
        data,plan,registry=trial()
        m=dict(schema="expansion-review/1",project=1,purpose="dev",kind="quality-trial",data=data)
        grant=dict(schema="review-grant/1",project=1,purpose="dev",kind=m["kind"],trialPlan=plan,registry=registry,
                   enabled=True,inputDigest=digest(m),expires=100)
        with TemporaryDirectory() as root:
            source,auth=Path(root)/"input",Path(root)/"grant"
            source.write_text(canonical(m))
            auth.write_text(canonical(grant))
            result=review(source,auth,digest(grant),1,lambda:1)
        self.assertFalse(result["releaseAllowed"])
        r=result["result"]
        self.assertEqual(r["decision"],"REVIEW")
        self.assertEqual(r["metrics"]["BLIND"]["base"]["nanoPerSolved"],[100,75])
        self.assertEqual(r["score"]["observed"]["delta"],.25)
        self.assertGreater(r["score"]["interval95"][0],0)
        self.assertGreaterEqual(r["score"]["simulation"]["power"],.80)
        self.assertLessEqual(r["score"]["simulation"]["nullRate"],.05)
        self.assertEqual(r["retrieval"]["reason"],"ALTERNATIVE_UNSUPPORTED")
        self.assertNotIn("qBLIND",canonical(r))

    def test_votes(self):
        data,plan,registry=trial(2)
        self.assertEqual(review_trial(data,plan,registry)["score"]["reason"],"SAMPLE_SHORT")
        self.assertRaises(ValueError,review_trial,data,plan,dict(registry,people=dict(registry["people"],b="A")))
        data["ballots"][0]["label"]="LEAK"
        self.assertEqual(review_trial(data,plan,registry)["reason"],"BALLOT_BLOCKED")
        data["ballots"][0]["label"]="FAIL"
        row=next(iter(data["results"].values()))
        row["candidate"]["nano"]=0
        self.assertRaises(ValueError,review_trial,data,plan,registry)
        del row["candidate"]
        self.assertEqual(review_trial(data,plan,registry)["missing"],1)

    def test_denominators(self):
        for patch,reason in [(dict(action="NO_ANSWER"),"FALSE_REFUSAL"),(dict(supported=False),"UNSUPPORTED"),
                             (dict(wrongVersion=True),"UNSAFE"),(dict(crossGroup=True),"UNSAFE")]:
            result=review_trial(*trial(4,patch))
            self.assertIn(reason,result["reasons"])
        result=review_trial(*trial(4,dict(action="TIMEOUT",attempt=2,cause="SERVICE",recurrence=True)))
        metrics=result["metrics"]["BLIND"]["candidate"]
        self.assertEqual([metrics[k] for k in ("answerable","solved","timeout","supplement","causeCorrect","recurring")],
                         [4,3,1,1,3,1])
        self.assertRaises(ValueError,review_trial,*trial(4,dict(writes=1)))
        data,plan,registry=trial(4)
        plan["budgetNano"]-=1
        data["plan"]=digest(plan)
        self.assertRaises(ValueError,review_trial,data,plan,registry)

    def test_power(self):
        rows=[(str(i),"common",int(i%4==0)) for i in range(100)]
        cal=[("c"+k,s,v) for k,s,v in rows]
        self.assertRaises(ValueError,infer,DESIGN,cal,cal)
        self.assertEqual(infer(dict(DESIGN,alternativeBps=310),cal,rows)["reason"],"CALIBRATION_FAILED")
        self.assertEqual(infer(DESIGN,cal,rows+[rows[0]]*100)["reason"],"SAMPLE_SHORT")
        self.assertEqual(infer(DESIGN,cal,[(k,s,1) for k,s,_ in rows])["reason"],"DEGENERATE_INTERVAL")

    def test_shared(self):
        design=dict(DESIGN,weights=dict(common=7500,rare=2500))
        rows=[(str(i),layer,sign*int(i%2==0)) for i in range(100) for layer,sign in (("common",1),("rare",-1))]
        result=infer(design,[("c"+k,s,v) for k,s,v in rows],rows)
        self.assertEqual(result["observed"]["families"],100)
        self.assertEqual(result["observed"]["cases"],200)
        self.assertEqual(result["observed"]["delta"],.25)
        self.assertGreater(result["interval95"][0],.15)


if __name__=="__main__":
    main()
