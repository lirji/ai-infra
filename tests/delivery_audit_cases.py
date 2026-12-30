"""对原清单执行缺项、依赖、独立性和过期反例，不生成正式回执。"""
import sys
from unittest import TestCase,main
sys.path.insert(0,"scripts")
from expansion_review import analyze,digest
from delivery_audit import inventory


def sample():
    tasks,groups=inventory()
    plan=dict(baseline=digest(tasks),scope="test",revision="v1",cases={},approvals={})
    rows={}
    for key in groups:
        plan["cases"][key]=dict(group=key,environment="SYNTHETIC",expected=dict(writes=0),binding="current")
        rows[key]=dict(case=key,run=key,binding="current",environment="SYNTHETIC",executor="a",
                       reviewer="b",start=1,end=2,actual=dict(writes=0),pending=0,evidence=["x","y"],blocker=None)
    return plan,rows


def check(plan,rows):
    plan["approvals"]={k:dict(digest=digest(row),expires=20) for k,row in rows.items()}
    return analyze("delivery-audit",dict(planDigest=digest(plan),observations=list(rows.values())),dict(acceptancePlan=plan),5)


class Review(TestCase):
    def test_complete_synthetic_stays_held(self):
        plan,rows=sample()
        self.assertEqual(len(rows),296)
        r=check(plan,rows)
        self.assertEqual(len(r["matchedTasks"]),75)
        self.assertEqual(r["decision"],"HOLD")
        self.assertIsNone(r["passedItems"])

    def test_mixed_coverage(self):
        plan,rows=sample()
        for k,row in rows.items():
            if k!="J8":
                row["environment"]=plan["cases"][k]["environment"]="ENTERPRISE"
        result=check(plan,rows)
        self.assertEqual(result["decision"],"HOLD")
        self.assertIsNone(result["passedItems"])
        rows["J8"]["reviewer"]="A"
        self.assertRaises(ValueError,check,plan,rows)

    def test_field_coverage(self):
        plan,rows=sample()
        for k,row in rows.items():
            row["environment"]=plan["cases"][k]["environment"]="ENTERPRISE"
        expected={"W09.01":"HARDWARE","W09.02":"HARDWARE","W10.07":"OFFSITE","W10.08":"OFFSITE"}
        r=check(plan,rows)
        self.assertEqual((r["decision"],r["coverageGaps"]),("HOLD",sorted(expected)))
        for k,v in expected.items():
            rows[k]["environment"]=plan["cases"][k]["environment"]=v
        self.assertEqual(check(plan,rows)["decision"],"REVIEW")

    def test_same_person(self):
        plan,rows=sample()
        rows["W11.03"]["reviewer"]="Ａ"
        self.assertRaises(ValueError,check,plan,rows)

    def test_gaps(self):
        plan,rows=sample()
        del rows["J8"]
        rows["G1"]["binding"]="old"
        r=check(plan,rows)
        self.assertEqual((r["overall"],r["stale"]),("NOT_RUN",1))
        self.assertIn("W11.03",r["unmatchedTasks"])
        self.assertLess(r["matchedDays"],600)
        rows["A02-F"].update(actual=None,blocker=dict(owner="qa",missing="review",disabled="release",resume="rerun"))
        self.assertEqual(check(plan,rows)["overall"],"BLOCKED")
        rows["A01-权限与风险"]["actual"]["writes"]=1
        r=check(plan,rows)
        self.assertEqual((r["overall"],r["dimensions"]["权限与风险"]["FAIL"]),("FAIL",1))

    def test_export(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from expansion_review import raw_digest,canonical,review
        plan,rows=sample()
        check(plan,rows)
        with TemporaryDirectory() as tmp:
            source,authorization=Path(tmp)/"export",Path(tmp)/"grant"
            scope=dict(kind="delivery-audit",purpose="review",project=1)
            data=dict(planDigest=digest(plan),observations=list(rows.values()))
            source.write_text(canonical(dict(scope,schema="expansion-review/1",data=data)))
            grant=dict(scope,schema="review-grant/1",acceptancePlan=plan,expires=10,enabled=True,
                       inputDigest=raw_digest(source.read_bytes()))
            authorization.write_text(canonical(grant))
            pin=raw_digest(authorization.read_bytes())
            report=review(source,authorization,pin,1,lambda:5)
            self.assertEqual(report["decision"],"HOLD")
            self.assertFalse(report["releaseAllowed"])
            self.assertRaises(ValueError,review,source,authorization,pin,1,lambda:10)

    def test_independence(self):
        plan,rows=sample()
        rows["J1"]["reviewer"]="a"
        self.assertRaises(ValueError,check,plan,rows)
        plan,rows=sample()
        rows["A09-跨系统"]["evidence"]=["x"]
        self.assertRaises(ValueError,check,plan,rows)


if __name__=="__main__":
    main()
