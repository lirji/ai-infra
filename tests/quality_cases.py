"""独立校验错误路由、成对题族、提示词冻结和精确成本解释。"""
from unittest import TestCase,main
import sys
sys.path.insert(0,"scripts")
from quality_review import boundary_cases, failures, paired, draft, cost_change


class Quality(TestCase):
    def test_gaps(self):
        s = dict(tenant="t",app="a",scope="g",source="feedback",event="e",task="t",topic="x",severity=2,
                 unresolved=True,escalated=True,at=10,observed=dict(authorized=True,available=True,sourceExists=False))
        case, = failures([s,s],[])["cases"]
        reviews = [dict(case=case,revision=i,actor="review" if i==4 else "owner",evidence="e",action=action,
                        cause="MISSING_SOURCE",fix="f",originalPassed=True,neighborsPassed=True)
                   for i,action in enumerate(("TRIAGED","ASSIGNED","FIXED","VERIFIED","REOPENED"),1)]
        self.assertEqual(failures([s,s],reviews)["gaps"][0]["score"],10)
        self.assertFalse(failures([s],reviews[:4])["gaps"])
        self.assertRaises(ValueError,failures,[s],reviews[:3]+[dict(reviews[3],neighborsPassed=False)])
        for patch in (dict(authorized=False),dict(authorized=True,available=False),dict(authorized=True,available=True)):
            self.assertRaises(ValueError,failures,[dict(s,observed=patch)],reviews)
        self.assertRaises(ValueError,failures,[s,dict(s,severity=1)],[])

    def test_pairs(self):
        cases=boundary_cases([dict(policy="returns",revision="v2",family="dev",days=14,approved=True)])
        self.assertEqual(len(cases),8)
        self.assertTrue(all(c["split"]=="DEV" for c in cases))
        base=dict(correct=False,citations=True,leak=False)
        rows=[dict(id=str(i),family=str(i),base=base,candidate=dict(base,correct=True),
                   risk="CRITICAL",reviewers=["a","b"],nano=3) for i in range(4)]
        for size in (2,4):
            result=paired(rows[:size],{"dev"},12)
            self.assertIsNone(result["interval95"])
            self.assertEqual(result["decision"],"HOLD")
            self.assertEqual(result["delta"],1)
        self.assertRaises(ValueError,paired,rows,{"1"},12)
        self.assertRaises(ValueError,paired,rows,{},11)
        self.assertRaises(ValueError,paired,[dict(rows[0],reviewers=["a","a"])]+rows[1:],{},12)
        rows[0]["candidate"]=base
        self.assertEqual(paired(rows,{},12)["decision"],"HOLD")

    def test_frozen_sample_plan(self):
        base=dict(correct=False,citations=True,leak=False)
        rows=[dict(id=str(i),family=str(i),risk="STANDARD",base=base,
                   candidate=dict(base,correct=i%2==0),reviewers=["a","b"],nano=1) for i in range(100)]
        plan=dict(minCases=90,minFamilies=30,strata=["STANDARD"],powerBps=8500)
        self.assertEqual(paired(rows,[],100,plan)["decision"],"REVIEW")
        self.assertEqual(paired(rows,[],100)["decision"],"HOLD")
        self.assertEqual(paired(rows,[],100,dict(plan,minCases=101))["reason"],"SAMPLE_SHORT")
        for row in rows:
            row["candidate"]["correct"]=True
        self.assertEqual(paired(rows,[],100,plan)["reason"],"DEGENERATE_INTERVAL")

    def test_prompt(self):
        parent=dict(revision=1,author="owner",body="A {{q}}",variables={"q":10},
                    protectedDigest="auth",schemaDigest="schema",maxBytes=20)
        candidate=dict(parent,body="B {{q}}")
        self.assertEqual(draft(parent,candidate,["x","y"])["state"],"DRAFT")
        for voters in ("bob", {"a":1,"b":2}, ["a","b","a"], ["x","X"], ["owner","b"]):
            self.assertRaises(ValueError,draft,parent,candidate,voters)
        for patch in (dict(body="{{z}}"),dict(body="{{q}} {{q}}"),dict(protectedDigest="changed"),dict(author="y")):
            self.assertRaises(ValueError,draft,parent,dict(candidate,**patch),["x","y"])

    def test_diagnosis(self):
        r=dict(app="a",model="m",purpose="q",request="1",nano=10)
        result=cost_change([r],[r,dict(r,request="2",nano=20),dict(r,request="3",model="x",nano=5)],lambda:True)
        self.assertEqual(result["deltaNano"],"25")
        self.assertEqual(result["facts"][0]["volumeNano"],"10")
        self.assertEqual(result["facts"][0]["averageNano"],"10")
        self.assertEqual(cost_change([r],[dict(r,nano=None)],lambda:True)["decision"],"HOLD")
        self.assertRaises(PermissionError,cost_change,[r],[r],iter([True,False]).__next__)


if __name__=="__main__":
    main()
