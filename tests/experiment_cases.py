"""实验仅使用本机合成证据，不连接真实模型或集群。"""
import sys
from unittest import TestCase,main
sys.path.insert(0,"scripts")
from experiment_checks import collaboration,training,placement,recovery,digest


class Experiments(TestCase):
    def test_verify(self):
        plan=dict(generator="g",verifier="v",evidence=["e"],budgetNano=20,deadlineMs=30)
        case=dict(case="1",risk="LOW")
        for name,n in zip("ABCD",[1,1,2,4]):
            calls=[dict(request=name+str(i),model="v" if i%2 else "g",state="DONE",nano=2,
                        verdict=("SUPPORTED" if i==3 else "CONTRADICTED") if i%2 else None,
                        evidence=["e"] if i%2 else []) for i in range(n)]
            case[name]=dict(correct=name=="D",accepted=name=="D",rule=True,calls=calls,totalMs=20,retrievalNano=1,writes=0)
        result=collaboration(plan,[case])
        self.assertEqual(result["gain"],1)
        self.assertEqual(result["paired"]["rescued"],1)
        wrong=dict(case,risk="CRITICAL",D=dict(case["D"],correct=False))
        result=collaboration(plan,[wrong])
        self.assertEqual(result["arms"]["D"]["wrongSupported"],1)
        self.assertEqual(result["decision"],"HOLD")
        self.assertRaises(ValueError,collaboration,dict(plan,budgetNano=19),[case])
        case["D"]["calls"][-1]["verdict"]="INSUFFICIENT"
        self.assertRaises(ValueError,collaboration,plan,[case])
        case["D"]["accepted"]=False
        self.assertEqual(collaboration(plan,[case])["decision"],"HOLD")

    def test_training(self):
        grant=dict(purpose="qa",expires=10,revoked=False,evidence="doc")
        row=dict(sample="1",family="dev",source="a",reviewed=True,supported=True)
        m=dict(base="b",teacher="t",train=[row],blind=["test"],grants=dict.fromkeys("bta",grant))
        p=dict(method="DISTILL",config="cfg",manifest=digest(m),purpose="qa",trainingCapNano=11,usefulTasks=4,maxForgettingBps=1)
        r=dict(plan=digest(p),checkpoint="ckpt",data=digest(m),config="cfg",trainingNano=10,validationNano=1,
               baseNano=4,candidateNano=1,criticalErrors=0,forgettingBps=0,baselineCorrect=0,candidateCorrect=1)
        for name in ("A","B"):
            self.assertEqual(training(p,m,dict(r,checkpoint=name),1)["decision"],"HOLD")
        self.assertEqual(training(p,m,r,1)["recoveryTasks"],4)
        self.assertRaises(ValueError,training,p,m,r,10)
        self.assertEqual(training(p,m,dict(r,candidateNano=4),1)["decision"],"HOLD")
        self.assertRaises(ValueError,training,p,m,dict(r,config="other"),1)
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import hashlib
        with TemporaryDirectory() as tmp:
            directory=Path(tmp)
            files=[]
            for kind in ("BASE","WEIGHTS","TOKENIZER","CONFIG","ADAPTER"):
                raw=kind.encode()
                (directory/kind).write_bytes(raw)
                files.append(dict(kind=kind,name=kind,size=len(raw),sha256=hashlib.sha256(raw).hexdigest()))
            a=dict(plan=digest(p),data=digest(m),config="cfg",code="build",seed=1,
                   evaluator="eval",runtime="runtime",approval="ticket",files=files)
            measured=dict(r,checkpoint=digest(a))
            reg=dict(artifact=a,evaluationDigest=digest(measured))
            self.assertEqual(training(p,m,measured,1,reg,directory)["decision"],"REVIEW")
            self.assertRaises(ValueError,training,p,m,dict(measured,checkpoint="B"),1,reg,directory)
            (directory/"ADAPTER").write_bytes(b"changed")
            self.assertRaises(ValueError,training,p,m,measured,1,reg,directory)
        row["family"]="test"
        self.assertRaises(ValueError,training,dict(p,manifest=digest(m)),m,r,1)

    def test_site(self):
        common=dict(purpose="qa",artifact="v",authWatermark=2,deleteWatermark=3,epoch=1)
        request=dict(common,state="NEW",regions=["local"],demand=2,priorities={"a":1,"b":1})
        a=dict(common,ref="a",region="local",healthy=True,budgetReachable=True,headroom=3,queueAge=2,sampledAt=1,expires=5)
        b=dict(a,ref="b",queueAge=1)
        self.assertEqual(placement(request,[a,b],2)["suggestion"],"b")
        for patch in (dict(deleteWatermark=2),dict(epoch=2),dict(budgetReachable=False),dict(region="other")):
            self.assertEqual(placement(request,[dict(a,**patch)],2)["decision"],"HOLD")
        self.assertEqual(placement(dict(request,state="UNKNOWN"),[a],2)["reason"],"LOOKUP_ONLY")
        from expansion_review import analyze
        history=dict(dispatched=False,session=False,kv=False,pending=False,checkedAt=1,expires=5)
        authority=dict(epoch=1,writer="a",quorum=True,phase="ACTIVE",expires=5)
        budget=dict(ref="B",known=True,expires=5)
        data=dict(request="req",sites=[dict(budget="B",revision=2,pool=s) for s in (a,b)])
        p=dict(request="req",app="x",revision=2,approval="ok",policy=request,history=history,budget=budget,
               authority=authority,maxAge=2,snapshots={s["pool"]["ref"]:digest(s) for s in data["sites"]})
        def check(plan=p,at=2):
            return analyze("placement/2",data,dict(placementPlan=plan),at)
        self.assertEqual(check()["suggestion"],"b")
        self.assertFalse(check()["dispatchAllowed"])
        for key in ("dispatched","session","kv","pending"):
            for value in (True,None):
                self.assertEqual(check(dict(p,history=dict(history,**{key:value})))["reason"],"LOOKUP_ONLY")
        self.assertEqual(check(dict(p,budget=dict(budget,known=False)))["reason"],"BUDGET_UNKNOWN")
        for change in (dict(phase="DRAIN"),dict(quorum=False),dict(epoch=2),dict(expires=2)):
            self.assertEqual(check(dict(p,authority=dict(authority,**change)))["reason"],"AUTHORITY_UNKNOWN")
        self.assertEqual(check(at=3)["excluded"],dict(a=["EXPIRED"],b=["EXPIRED"]))
        b.update(authWatermark=1,deleteWatermark=0,budgetReachable=False)
        self.assertRaises(ValueError,check)
        p["snapshots"]["b"]=digest(data["sites"][1])
        self.assertEqual(check()["excluded"]["b"],["BUDGET","AUTH_LAG","DELETE_LAG"])
        self.assertEqual(check()["suggestion"],"a")
        plan=dict(source="a",target="b",epoch=1,maxRto=4,maxRpo=1)
        stages=["OBSERVE","DRAIN","FENCED","RESTORED","VERIFIED","ACTIVE"]
        events=[dict(stage=s,at=10+i,site="b" if i>=3 else "a",epoch=1+int(i>=3),evidence=s,
                     pending=0,oldWriterRejected=True,isolated=True,recoveredThrough=9,authorized=True,fullCapacity=True)
                for i,s in enumerate(stages)]
        self.assertIsNone(recovery(plan,events)["rpo"])
        self.assertEqual(recovery(plan,events)["decision"],"HOLD")
        plan.update(confirmedAt=9,confirmedSeq=15,recoveredSeq=15,maxMissing=0,maxCapacity=5)
        result=recovery(plan,events)
        self.assertEqual((result["rpo"],result["recoveryPointAge"]),(0,1))
        self.assertEqual(result["decision"],"REVIEW")
        self.assertEqual(recovery(dict(plan,recoveredSeq=14),events)["decision"],"HOLD")
        self.assertEqual(recovery(dict(plan,maxCapacity=4),events)["decision"],"HOLD")
        self.assertEqual(recovery(dict(plan,maxRto=3),events)["decision"],"HOLD")
        for patch in (dict(pending=1),dict(isolated=False),dict(oldWriterRejected=False),dict(authorized=False)):
            self.assertRaises(ValueError,recovery,plan,events[:-1]+[dict(events[-1],**patch)])


if __name__=="__main__":
    main()
