"""六套本地小文件只验证登记、重建和核算，不执行训练。"""
import hashlib
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase,main

sys.path.insert(0,"scripts")
from expansion_review import analyze,digest


def sample(root,wrong=False):
    parent=hashlib.sha256(b"BASE").hexdigest()
    right=dict(purpose="qa",expires=50,revoked=False,evidence="ticket")
    row=dict(id="one",family="train",source="doc",support="review")
    case=dict(family="blind",set="BLIND",task="qa",gold="yes",critical=True)
    cases=dict(a=case,b=dict(case,family="old",set="RETAIN",critical=False))
    plan=dict(parent=parent,purpose="qa",cases=cases,rights={k:right.copy() for k in (parent,"teacher","doc")},
              sources=dict(DISTILL=dict(teacher="teacher",samples=[row]),SUPERVISED=dict(teacher=None,samples=[row])),
              capNano=12,usefulTasks=4,forgettingBps=0,repeatBps=0,latencyMs=100,seed=1)
    data=dict(planDigest=digest(plan),arms={})
    grant=dict(trainingPlan=plan,registrations={},purpose="qa")
    for name in ("BASE","DISTILL","SUPERVISED"):
        base=name=="BASE"
        arm=data["arms"][name]=dict(dataNano=0,trainingNano=0 if base else 10,validationNano=int(not base),
                             adaptationNano=0,retrainNano=0,overheadNano=0,runs=[])
        registrations=grant["registrations"][name]=[]
        for i in range(2):
            files=[]
            folder=root/name/str(i)
            folder.mkdir(parents=True)
            for k in ("BASE","TOKENIZER","CONFIG","WEIGHTS","ADAPTER"):
                raw=(k if k=="BASE" else k+name+str(i)).encode()
                (folder/k).write_bytes(raw)
                files.append(dict(name=k,kind=k,size=len(raw),sha256=hashlib.sha256(raw).hexdigest()))
            build=name+str(i)
            config=dict(method=name,manifest=digest(plan["sources"].get(name,parent)),config="cfg",
                        parent=parent,trial=digest(plan),build=build)
            artifact=dict(plan=digest(config),data=config["manifest"],config="cfg",code="c",seed=1,
                          evaluator="eval",runtime="runtime",approval="approved",files=files)
            result=dict(answer="yes",nano=4 if base else 1,ms=10)
            old=dict(result,answer="no") if wrong and not base and i else result.copy()
            run=dict(build=build,checkpoint=digest(artifact),rows=dict(a=result,b=old))
            registrations.append(dict(artifact=artifact,evaluationDigest=digest(run)))
            arm["runs"].append(run)
    return data,grant


class Trial(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)

    def check(self,data,grant,now=1):
        return analyze("training-trial",data,grant,now,self.root)

    def test_recovery(self):
        d,g=sample(self.root)
        report=self.check(d,g)
        self.assertEqual(report["arms"]["DISTILL"]["recoveryTasks"],4)
        self.assertEqual(report["decision"],"REVIEW")
        for name in ("DISTILL","SUPERVISED"):
            d["arms"][name]["overheadNano"]=3
        self.assertEqual(self.check(d,g)["decision"],"HOLD")
        self.assertRaises(ValueError,self.check,d,g,50)

    def test_substitution(self):
        d,g=sample(self.root)
        (self.root/"DISTILL"/"1"/"ADAPTER").write_bytes(b"other")
        self.assertRaises(ValueError,self.check,d,g)

    def test_forgetting(self):
        d,g=sample(self.root,True)
        r=self.check(d,g)
        self.assertEqual(r["arms"]["SUPERVISED"]["forgotten"],1)
        self.assertEqual(r["decision"],"HOLD")
        d["arms"]["BASE"]["runs"][0]["rows"]["a"]["nano"]=99
        self.assertRaises(ValueError,self.check,d,g)


if __name__=="__main__":
    main()
