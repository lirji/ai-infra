"""合成三轮覆盖八个容量判据，不能据此宣称达到目标环境容量。"""
from copy import deepcopy
import sys
from unittest import TestCase,main
sys.path.insert(0,"scripts")
from expansion_review import analyze,digest
from task_capacity import POOLS


def fixture():
    count=348*3600+1042*300
    observations=[
        dict(steady=348*3600,burst=1042*300,hot=count*6//10,sent=count,confirmed=count-2,
             replayed=1,isolated=1,pending=0,worstWaitMs=90,recoveredSec=900),
        dict(rows=100,bytes=3000,walBytes=4000,free=40,total=100,lagMs=3,missingBlocked=True),
        dict(ms=[500]*98+[1500,2000],maxBytes=1024,pageSize=50,missing=0,duplicates=0,expiredDenied=True),
        dict(baseline=[100]*100,ingest=[105]*100,rebuild=[110]*100,timeouts=0,incorrect=0,rejects=0),
        dict(backlogHours=24,seconds=7200,arrivals=2160000,confirmed=2160300,initial=300,repeated=21600,
             isolated=1,stalledSec=300,alertSec=305),
        dict(source="image",restored="image",expectedRevision=12,actualRevision=12,missingDenied=True,oldVisible=0),
        dict(onlineMs=110,lookupMs=60,revokeMs=50,worstWaitMs=80,budget=12,spent=10,pending=2,deadlocks=0,saturated=True),
        dict(gapAt=1,detectedAt=121,bootBefore="first",bootAfter="second",singleCapacity=100,demand=100,frozen=True)]
    return {"C"+str(i):[dict(boot=f"{i}-{j}",observations=deepcopy(obs)) for j in range(3)]
            for i,obs in enumerate(observations,1)}


def capacity_plan(runs,total=40):
    pools={k:dict(login=k,limit=6,perReplica=2,privileged=False) for k in POOLS}
    plan=dict(environment="SYNTHETIC",waitMs=100,lagMs=4,onlineMs=120,periodSec=60,
              connections=dict(maximum=total,reserved=10,replicas=2,surge=1,pools=pools),
              runs={k:list(map(digest,v)) for k,v in runs.items()})
    return plan


def check(runs,total=40):
    plan=capacity_plan(runs,total)
    return analyze("task-capacity/1",dict(runs=runs),dict(capacityPlan=plan),1)


class Capacity(TestCase):
    def test_limits(self):
        runs=fixture()
        report=check(runs)
        self.assertEqual((report["decision"],report["failed"]),("HOLD",[]))
        self.assertEqual(report["scenarios"]["C3"][0]["p99"],1500)
        self.assertEqual(report["connections"]["headroom"],0)
        self.assertEqual(check(runs,39)["connections"]["decision"],"HOLD")
        for key,patch in enumerate((dict(pending=1),dict(free=14),dict(maxBytes=1048577),dict(timeouts=1),
                                    dict(confirmed=1),dict(actualRevision=11),dict(spent=11),dict(detectedAt=122)),1):
            runs[f"C{key}"][2]["observations"].update(patch)
        self.assertEqual(len(check(runs)["failed"]),8)

    def test_missing(self):
        runs=fixture()
        runs["C2"][0]["boot"]="1-0"
        self.assertRaises(ValueError,check,runs)
        runs=fixture()
        runs["C8"].pop()
        self.assertRaises(ValueError,check,runs)


if __name__=="__main__":
    main()
