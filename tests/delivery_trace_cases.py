"""合成材料验证事件顺序、告警、未决和回退约束，不能作正式签结。"""
import sys
from unittest import TestCase,main
sys.path.insert(0,"scripts")
from delivery_trace import SCENARIOS,MIGRATION,digest
from expansion_review import analyze


def fixture():
    runs={}
    def add(name,steps,checks):
        runs[name]=dict(key="key-"+name,owner="operations",pending=0,
                        checks=dict.fromkeys(checks.split(),True),
                        events=[dict(stage=s,at=i,receipt=f"{name}-{s}") for i,s in enumerate(steps)])
    for case,(causes,checks) in SCENARIOS.items():
        add(case+"-CONTROL",["BASELINE","COMPLETE"],"normal")
        for mode in ("SINGLE","COMBINED"):
            events=["BASELINE"]+causes.split()[:1 if mode=="SINGLE" else None]
            events.extend("MONITOR ISOLATE ACK RECONCILED NEGATIVE_RETEST APPROVED RECOVERED".split())
            add(case+"-"+mode,events,"isolatedEffect" if mode=="SINGLE" else checks)
    add("MIGRATION",MIGRATION,"oldClient dualRead shadowEqual singleWriter approvedScope oneFactor enoughSamples observationComplete twoNodes actualRoute pendingQueryable noNewDispatch noDuplicateCharge oldWriterRejected stableVerified")
    return dict(runs=runs)


def check(data,**patch):
    plan=dict(environment="SYNTHETIC",revision="r",executor="dev",reviewer="ops",maxAckSeconds=300)
    plan.update(patch)
    plan["runs"]={k:dict(binding=digest(["r",plan["environment"],k,row]),expires=101) for k,row in data["runs"].items()}
    return analyze("delivery-trace/1",data,dict(traceApproval=plan),100)


class Trace(TestCase):
    def test_hold(self):
        data=fixture()
        r=check(data)
        self.assertEqual((r["decision"],r["runs"],r["failed"]),("HOLD",25,{}))
        self.assertTrue(check(data,maxAckSeconds=1)["failed"])
        for case in SCENARIOS:
            key=case+"-COMBINED"
            data["runs"][key]["pending"]=1
        data["runs"]["MIGRATION"]["checks"]["oldWriterRejected"]=False
        result=check(data)
        self.assertEqual(result["pending"],8)
        self.assertEqual(result["failed"]["MIGRATION"],["oldWriterRejected"])

    def test_observed_migration(self):
        trace=fixture()
        for e in trace["runs"]["MIGRATION"]["events"]:
            e["at"]*=5
        frozen=dict(environment="SYNTHETIC",revision="r",executor="dev",reviewer="ops",maxAckSeconds=300)
        frozen["runs"]={k:dict(binding=digest(["r","SYNTHETIC",k,row]),expires=101) for k,row in trace["runs"].items()}
        plan=dict(trace=frozen,nodes=["east","west"],minimumSamples=2,minimumSeconds=1)
        observations={}
        for phase,route,start in (("pilot",5,25),("fallback",6,45)):
            spec=plan[phase]=dict(build=phase,snapshot="s"+str(route),route=route,authority=7)
            observations[phase]=[dict(spec,node=node,at=start+i,request=phase+node+str(i),writes=0,
                charges=1,expectedNano=4,actualNano=4) for node in plan["nodes"] for i in range(2)]
        def audit():
            plan["observationDigest"]=digest(observations)
            return analyze("delivery-trace/2",dict(trace=trace,observations=observations),dict(migrationApproval=plan),100)
        self.assertEqual(audit()["failed"],{})
        row=observations["fallback"][0]
        for field,value in (("build","pilot"),("actualNano",5),("charges",2),("writes",1),("node","west")):
            old=row[field]
            row[field]=value
            self.assertIn("MIGRATION",audit()["failed"])
            row[field]=old
        row["request"]=observations["pilot"][0]["request"]
        self.assertRaises(ValueError,audit)

    def test_order(self):
        data=fixture()
        events=data["runs"]["J3-COMBINED"]["events"]
        events[2]["stage"],events[3]["stage"]=events[3]["stage"],events[2]["stage"]
        self.assertRaises(ValueError,check,data)
        data=fixture()
        data["runs"]["J2-CONTROL"]["key"]=data["runs"]["J1-CONTROL"]["key"]
        self.assertRaises(ValueError,check,data)
        data=fixture()
        self.assertRaises(ValueError,check,data,reviewer="ＤＥＶ")
        self.assertRaises(ValueError,check,data,reviewer="DEV")
        del data["runs"]["J8-SINGLE"]
        self.assertRaises(ValueError,check,data)


if __name__=="__main__":
    main()
