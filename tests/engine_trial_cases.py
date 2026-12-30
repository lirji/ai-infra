"""三轮双池合成回放，含功率断采、设备替换、失败及单因素污染。"""
import sys
from unittest import TestCase,main
from unittest.mock import patch

sys.path[:0]=["scripts","runtime"]
from device_sample import snapshot
from expansion_review import analyze,digest
from engine_trial import energy


def sample():
    card=dict(model="gpu",driver="d",firmware="f",capacityMiB=128)
    base=dict(image="im",parent="weights",tokenizer="token",batch="8",cache="on",precision="fp16",
              draft="none",split="no",replicas="1")
    arrivals=[dict(tenant=str(i%4),question=str(i),pool="BATCH" if i%2 else "INTERACTIVE",atUs=i*100) for i in range(100)]
    plan=dict(devices=dict(gpu=card),maxSkewUs=1000,maxGapUs=500000,electricityNanoPerKwh=3600000000,
              fixedNanoPerHour=0,arrivals=arrivals,dataset="d",intervalUs=1000000,firstLimitUs=100,
              totalLimitUs=200,tpotLimitUs=100,base=base,candidate=dict(base,batch="16"),factor="batch",rounds=3)
    runs=[]
    for i in range(6):
        start=i*1000000
        config=plan["candidate" if i%2 else "base"]
        points=[dict(atUs=start+t,uncertaintyUs=20,
                     devices=dict(gpu=dict(card,usedMiB=30,powerMw=80000 if i%2 else 100000)))
                for t in (0,500000,1000000)]
        samples=[dict(arrival=a.copy(),result=dict(tenant=a["tenant"],ordinal=j,status="OK",correct=True,
                   firstUs=50,totalUs=150,lastTokenUs=140,tokens=4)) for j,a in enumerate(arrivals)]
        runs.append(dict(launch=str(i),startUs=start,durationUs=1000000,config=digest(config),points=points,samples=samples))
    return plan,runs


def check(plan,runs):
    return analyze("engine-trial",dict(planDigest=digest(plan),runs=runs),dict(enginePlan=plan),1)


class Lab(TestCase):
    def test_advice(self):
        p=dict(revision="v",current=4,minimum=1,maximum=5,reserve=2,queueTarget=2,lowBps=2000,
               periodSec=10,cooldownUntil=0,freeRequiredMiB=30)
        windows=[dict(end=i*10,revision="v",queue=0,loadBps=100,unknown=0,inflight=0,
                      freeMiB=40,healthy=True) for i in range(1,11)]
        def action(now=100):
            return analyze("pool-advice",dict(planDigest=digest(p),windows=windows),dict(capacityPlan=p),now)["action"]
        self.assertEqual(action(),"RECHECK_BEFORE_REMOVE")
        self.assertEqual(action(110),"FREEZE")
        windows[-1]["inflight"]=1
        self.assertEqual(action(),"DRAIN")
        windows[-1]["unknown"]=1
        self.assertEqual(action(),"KEEP")
        for row in windows[-3:]:
            row["queue"]=3
        self.assertEqual(action(),"ADD_ONE")
        windows[-1]["freeMiB"]=1
        self.assertEqual(action(),"KEEP")
        windows.pop(3)
        self.assertEqual(action(),"FREEZE")

    def test_collect(self):
        line="GPU-1, device, 555, firmware, 4096, 2048, 120.125"
        with patch("device_sample.subprocess.check_output",return_value=line):
            self.assertEqual(snapshot()["devices"]["GPU-1"]["powerMw"],120125)
        for text in ("",line+"\n"+line,line.replace("120.125","N/A")):
            with patch("device_sample.subprocess.check_output",return_value=text):
                self.assertRaises(ArithmeticError if "N/A" in text else ValueError,snapshot)

    def test_power(self):
        p,r=sample()
        result=check(p,r)
        self.assertEqual(result["decision"],"REVIEW")
        self.assertEqual(result["runs"][0]["meter"]["costNano"],100000)
        self.assertEqual(result["runs"][1]["pools"]["BATCH"]["samples"],50)
        points=r[0]["points"]
        points[1]["devices"]["gpu"]["powerMw"]=200000
        self.assertEqual(energy(p,points,250000,750000)["costNano"],87500)

    def test_invalid(self):
        for mutate in (lambda p,r:r.pop(),lambda p,r:r[0]["points"].pop(1),
                       lambda p,r:r[0]["points"][1]["devices"]["gpu"].update(driver="x"),
                       lambda p,r:r[0]["points"][0].update(atUs=1),
                       lambda p,r:r[0]["samples"][0]["arrival"].update(question="other"),
                       lambda p,r:r[1].update(launch="0"),lambda p,r:p["candidate"].update(cache="no"),
                       lambda p,r:r[0]["points"][1].update(uncertaintyUs=2000)):
            p,r=sample()
            mutate(p,r)
            self.assertRaises(ValueError,check,p,r)

    def test_failure(self):
        for change in (dict(status="TIMEOUT"),dict(correct=False),dict(lastTokenUs=None)):
            p,r=sample()
            r[1]["samples"][0]["result"].update(change)
            result=check(p,r)
            self.assertEqual(result["decision"],"HOLD")
            self.assertEqual(result["runs"][1]["meter"]["costNano"],80000)


if __name__=="__main__":
    main()
