"""合成五个有独立送达凭据的原始创建窗，复算千单、跨窗工时和净损失。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,main
from uuid import uuid4
import task_value_cases
from expansion_review import analyze,canonical,digest,review
from task_economics import CATEGORIES
from task_charges import reconcile
import json
from work_allocation import allocate

USD=10**9


def window(root,index,*,same_worker=False,duplicate=False):
    case=task_value_cases.Value()
    case.setUp()
    try:
        case.root=root/str(index)
        case.root.mkdir(exist_ok=True)
        context,receipt=case.delivery_sample()
        data=case.data
        case.snapshot["manifest"].update(start=index,end=index+1)
        w=data["window"]
        w.update(start=index,end=index+1)
        original=w["tasks"].pop()
        link=w["links"].pop()
        usage=data["usage"].pop()
        outcome=data["outcomes"][0]
        data["outcomes"]=[]
        start,finish=case.events
        case.events=[]
        case.spec["delivery"]["rows"]=[]
        case.spec.update(finance=None)
        case.spec["handling"].update(schema="work-log/2",allocations=[])
        for i in range(index*200,(index+1)*200):
            key=f"t{i}"
            request=str(uuid4())
            w["tasks"].append(dict(original,task=key,created=index))
            w["links"].append(dict(link,task=key,request=request))
            data["usage"].append(dict(usage,id=request,nanoUsd=2400000000))
            statuses=[("OPEN",6)]
            if i<50:
                statuses.extend([("SOLVED",7),("REOPENED",8)])
            statuses.append(("SOLVED" if i<900 else "UNSOLVED",20))
            for version,(status,at) in enumerate(statuses,1):
                data["outcomes"].append(dict(outcome,id=f"{key}-{version}",task=key,status=status,version=version,at=at))
            for event in (start,finish):
                e=dict(event,taskRef=key,operationRef=key,stepRef=key,runRef=key,streamRef=key,
                       eventId=key+event["eventId"],refs=event["refs"].copy())
                if "requestId" in e["refs"]:
                    e["refs"]["requestId"]=request
                case.events.append(e)
            if i<600:
                proof=dict(receipt,taskRef=key,receiptRef="t0" if duplicate and i==200 else key,
                           operationRef=key,requestId=request,openVersion=version-1,closeVersion=version)
                case.spec["delivery"]["rows"].append(proof)
                data["outcomes"][-1]["evidence"]=digest(dict(context=context,receipt=proof))
            elif i<900:
                case.spec["handling"]["rows"].append(dict(workerRef="t600" if same_worker and i==800 else key,
                      workRef=key,taskRef=key,activity="ANSWER",at=10,seconds=10,recordedAt=80,
                      revision=1,voided=False,evidenceRef="work"))
        data["usage"].append(data["usage"][0].copy())
        case.prepare()
        case.spec["publication"]=dict(schema="task-publication/2",streamId=str(uuid4()),batchRef=str(index),
              sequence=1,fromExclusive=0,throughInclusive=400,previousDigest="0"*64,archiveRef="archive",
              pageDigests=[case.spec["steps"]["sha256"]])
        return case.prepare()[2]
    finally:
        case.doCleanups()


def entry(request,minor,version=1,mode="DELTA"):
    return dict(provider="cloud",account="tenant",line=request,version=version,request=request,
                currency="USD",scale=2,bookedAt=5,price="p",fx="usd",mode=mode,minor=minor,
                reverses=None,approval=None)


def freeze(groups):
    plan=dict(project=1,cutoff=100,rates=dict(usd=dict(currency="USD",numerator=1,denominator=1)),seals=[])
    rows=[]
    previous=None
    for i,group in enumerate(groups,1):
        batch=dict(revision=i,previous=previous,through=100*i//len(groups),rows=group)
        rows.append(batch)
        previous=digest(batch)
        plan["seals"].append(dict(digest=previous,author="billing",reviewer="review",reason="adjust",receipt=str(i)))
    return rows,plan


class Portfolio(TestCase):
    def test_child_operation(self):
        from operation_ledger import crosscheck
        portfolio=dict(cutoff=100)
        events={}
        data=dict(operations=[],gateway=[])
        charges={}
        for request,parent,kind in (("root",None,"INFERENCE"),("child","root","SUMMARY")):
            common=dict(request=request,operation=request,parent=parent,purpose=kind)
            data["operations"].append(dict(common,step=request,run="run",attempt=1,task="task",registered=5))
            data["gateway"].append(dict(common,state="SUCCEEDED",dispatched=6,meter=request))
            charges[request]=request
            events[request]=dict(operationRef=request,stepRef=request,taskRef="task",runRef="run",attempt=1,
                                 kind=kind,state="SUCCEEDED",parentRef=parent)
        def check():
            pins=dict(portfolio=digest(portfolio),operations=digest(data["operations"]),gateway=digest(data["gateway"]))
            return crosscheck(data,pins,portfolio,events,charges,dict(root="root"))
        self.assertEqual(check()["decision"],"REVIEW")
        data["gateway"][0]["dispatched"]=7
        self.assertEqual(check()["decision"],"HOLD")
        data["gateway"][0]["dispatched"]=6
        data["operations"][1]["parent"]=data["gateway"][1]["parent"]=None
        self.assertEqual(check()["decision"],"HOLD")

    def test_adjustments(self):
        for mode in ("DELTA","REPLACE"):
            a=entry("r",1200,mode=mode)
            b=entry("r",300 if mode=="DELTA" else 1500,2,mode)
            c=dict(entry("r",-200 if mode=="DELTA" else 1300,3,mode),reverses=2,approval="credit")
            def audit(groups):
                return reconcile(*freeze(groups),1,100,dict(r=13*USD))
            result=audit([[a],[a,b],[c,c]])
            self.assertEqual([v["knownNano"] for v in result["revisions"]],[str(v*USD) for v in (12,15,13)])
            self.assertEqual(result["differences"],0)
            for patch in (dict(approval=None),dict(reverses=1),dict(minor=-2000),dict(price="other"),
                          dict(currency="EUR"),dict(request="unknown"),dict(version=4)):
                self.assertRaises(ValueError,audit,[[a],[b],[dict(c,**patch)]])
            self.assertRaises(ValueError,audit,[[a],[b],[c,dict(c,minor=99)]])
            self.assertEqual(audit([[a]])["decision"],"HOLD")

    def test_fx(self):
        rows,plan=freeze([[dict(entry("r",3),currency="X",fx="x",scale=9)]])
        plan["rates"]["x"]=dict(currency="X",numerator=1,denominator=2)
        self.assertEqual(reconcile(rows,plan,1,100,dict(r=2))["differences"],0)
        rows[0]["rows"][0]["minor"]=5
        self.assertRaises(ValueError,reconcile,rows,plan,1,100,dict(r=2))
        rows[0]["rows"][0]["minor"]=3
        plan["seals"][0]["reviewer"]="billing"
        self.assertRaises(ValueError,reconcile,rows,plan,1,100,dict(r=2))

    def test_labor(self):
        a=dict(workerRef="w",workRef="a",taskRef="t42",activity="ANSWER",at=10,seconds=60,recordedAt=80,
               revision=1,voided=False,evidenceRef="log")
        b=dict(a,workRef="b",taskRef="other",at=50,seconds=40,recordedAt=90)
        log=dict(schema="work-log/2",rows=[a,a,b],allocations=[])
        tasks=dict(t42=1,other=1)
        self.assertIsNone(allocate(log,tasks,100)[2])
        log["allocations"].append(dict(workerRef="w",start=50,end=70,ruleRevision="r1",evidenceRef="split",
                                       shares=[dict(workRef=k,revision=1,seconds=10) for k in "ab"]))
        self.assertEqual(sum(allocate(log,tasks,100)[2].values()),80)
        log["allocations"].clear()
        b["workerRef"]="v"
        self.assertEqual(sum(allocate(log,tasks,100)[2].values()),100)

    def test_thousand(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)/"windows"
            root.mkdir()
            pins=[window(root,i) for i in range(5)]
            costs=dict(TOOLS=600,INFRA=900,KNOWLEDGE=700,REWORK=600,SYSTEM=900,LOSS=500)
            source=dict(schema="task-economics/1",revision="r",evidenceRef="ledger",currency="USD",coverage=sorted(CATEGORIES),
                        laborNanoPerSecond=USD,investmentNano=1200*USD,qualityRef="paired",qualityPassed=True,
                        cohort=[dict(taskRef="t"+str(i),stratum="easy" if i<700 else "hard",
                                     severity="SEVERE" if i<2 else "NONE",evidenceRef="case") for i in range(1000)],
                        controls=[dict(stratum=k,nanoPerTask=v*USD,evidenceRef="control") for k,v in [("easy",9),("hard",19)]],
                        lines=[dict(id=k,category=k,nano=v*USD,reverses=None,evidenceRef="receipt") for k,v in costs.items()])
            def check():
                plan=dict(project=1,tenant="alpha",app="support",start=0,end=5,cutoff=100,windows=pins,
                          tasks=1000,financeDigest=digest(source))
                return analyze("task-portfolio",dict(finance=source),dict(project=1,portfolio=plan),100,root.parent/"checkpoint")
            r=check()
            # 通过实际受控导出入口复验摘要、授权范围与原页读取。
            scope=dict(project=1,kind="task-portfolio",purpose="portfolio")
            source_path,grant_path=Path(tmp)/"input",Path(tmp)/"grant"
            payload=dict(scope,schema="expansion-review/1",data=dict(finance=source))
            grant=dict(scope,schema="review-grant/1",inputDigest=digest(payload),enabled=True,expires=200,
                       portfolio=dict(project=1,tenant="alpha",app="support",start=0,end=5,cutoff=100,
                                      windows=pins,tasks=1000,financeDigest=digest(source)))
            source_path.write_text(canonical(payload))
            grant_path.write_text(canonical(grant))
            self.assertEqual(review(source_path,grant_path,digest(grant),1,lambda:110)["result"],r)
            self.assertEqual(r["decision"],"REVIEW",r["reasonCodes"])
            self.assertEqual((r["actualNano"],r["netNano"],r["roi"]),(str(9600*USD),str(2400*USD),"2"))
            metrics=r["economics"]
            self.assertEqual((metrics["severePerThousand"],metrics["aiOnlyRate"],metrics["reopenRate"]),("2","0.6","0.05"))
            self.assertAlmostEqual(float(metrics["costPerResolutionUsd"]),9600/900)
            bills=[entry(link["request"],240) for i in range(5)
                   for link in json.loads((root/str(i)/"cost").read_text())["data"]["window"]["links"]]
            ledger=dict(operations=[],gateway=[])
            for i in range(5):
                snapshot=json.loads((root/str(i)/"cost").read_text())["data"]
                for link,meter in zip(snapshot["window"]["links"],snapshot["usage"]):
                    key=link["task"]
                    common=dict(request=link["request"],operation=key,parent=None,purpose="INFERENCE")
                    ledger["operations"].append(dict(common,task=key,run=key,step=key,attempt=1,registered=10))
                    ledger["gateway"].append(dict(common,dispatched=11,state="SUCCEEDED",meter=digest(meter)))
            def linked():
                pins=dict(portfolio=digest(grant["portfolio"]),operations=digest(ledger["operations"]),
                          gateway=digest(ledger["gateway"]))
                return analyze("task-portfolio",dict(finance=source,ledger=ledger),dict(grant,operationPlan=pins),
                               100,root.parent/"checkpoint")
            self.assertEqual(linked()["operationAudit"]["decision"],"REVIEW")
            ledger["operations"][0]["parent"]=ledger["gateway"][0]["parent"]=ledger["operations"][-1]["request"]
            self.assertEqual(linked()["operationAudit"]["differences"],1)
            ledger["operations"][0]["parent"]=ledger["gateway"][0]["parent"]=None
            ledger["gateway"][-1]["state"]="UNKNOWN"
            self.assertIsNone(linked()["roi"])
            ledger["gateway"].pop()
            ledger["gateway"].append(dict(ledger["gateway"][0],request=str(uuid4())))
            self.assertEqual(linked()["operationAudit"]["differences"],2)
            def charged():
                batches,scope=freeze([bills])
                return analyze("task-portfolio",dict(finance=source,charges=batches),
                               dict(grant,chargePlan=scope),100,root.parent/"checkpoint")
            self.assertEqual(charged()["roi"],"2")
            bills[0]["minor"]=239
            mismatch=charged()
            self.assertEqual(mismatch["chargeAudit"]["differences"],1)
            self.assertIsNone(mismatch["roi"])
            self.assertIn("CHARGE_DIFFERENCE",mismatch["reasonCodes"])
            source["lines"].append(dict(id="loss2",category="LOSS",nano=3000*USD,reverses=None,evidenceRef="loss2"))
            r=check()
            self.assertEqual((r["actualNano"],r["netNano"],r["roi"]),(str(12600*USD),str(-600*USD),"-0.5"))
            source["controls"]=[]
            self.assertIsNone(check()["roi"])
            pins[4]=window(root,4,same_worker=True)
            self.assertIn("LABOR_CONFLICT",check()["reasonCodes"])
            pins[1]=window(root,1,duplicate=True)
            self.assertRaises(ValueError,check)
            pins[1]=pins[2]
            self.assertRaises(ValueError,check)


if __name__=="__main__":
    main()
