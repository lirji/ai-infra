"""跨窗精确对账、同请求跨度并集和证据权限反例。"""
from copy import deepcopy
from fractions import Fraction
from unittest import main,TestCase
import sys
sys.path.insert(0,"scripts")
from ops_diagnosis import diagnose
from v9_evaluation import digest


def scope(data,intent):
    plan=dict(intent=intent,app="returns")
    for side,start in (("base",10),("current",20)):
        plan[side]=dict(start=start,end=start+10,source="snapshot-"+side,expected=len(data[side]),snapshot=digest(data[side]))
    return dict(ops=True,billing=intent=="COST",diagnosis=plan)


def sample():
    def row(key,at):
        def span(name,phase,start,end,parent="ROOT"):
            return dict(id=name,parent=parent,phase=phase,request=key,trace="trace-"+key,startUs=start,endUs=end)
        return dict(request=key,trace="trace-"+key,at=at,app="returns",durationUs=100,
                    spans=[span("a","QUEUE",0,10),span("b","CONNECT",10,20),span("c","FIRST_TOKEN",20,60),
                           span("d","BODY",60,100),span("e","TOOL",50,70),span("f","TOOL",52,65,"e")])
    return dict(base=[row("old",10)],current=[row(str(i),29) for i in range(20)])


def execute(data,intent="LATENCY",grant=None):
    g=grant or scope(data,intent)
    return diagnose(data,g,lambda:g,30)


class Diagnosis(TestCase):
    def test_latency(self):
        data=sample()
        data["current"][-1]["durationUs"]=120
        report=execute(data)
        self.assertEqual(report["decision"],"HOLD")
        window=report["windows"]["current"]
        self.assertEqual(window["p95"]["durationUs"],100)
        self.assertEqual(window["slowest"]["unobservedUs"],20)
        self.assertEqual(window["slowest"]["segmentsUs"],dict(QUEUE=10,CONNECT=10,FIRST_TOKEN=30,
                     BODY=30,UNOBSERVED=20,**{"FIRST_TOKEN+TOOL":10,"BODY+TOOL":10}))
        self.assertEqual(window["slowest"]["requestRef"],digest(["19","trace-19"]))
        data["current"]=[]
        self.assertIsNone(execute(data)["windows"]["current"]["p95"])

    def test_rejections(self):
        data=sample()
        for change in (dict(trace="another"),dict(request="old"),dict(parent="f"),dict(startUs=49),
                       dict(id="a"),dict(endUs=71),dict(phase="sql")):
            other=deepcopy(data)
            other["current"][0]["spans"][-1].update(change)
            self.assertRaises(ValueError,execute,other)
        for change in (dict(app="other"),dict(at=30),dict(request="old"),dict(url="example")):
            other=deepcopy(data)
            other["current"][0].update(change)
            self.assertRaises(ValueError,execute,other)
        g=scope(data,"LATENCY")
        self.assertRaises(ValueError,diagnose,data,g,iter([g,g,{}]).__next__,30)
        for key,value in (("snapshot","bad"),("start",19),("end",29)):
            other=deepcopy(g)
            other["diagnosis"]["current"][key]=value
            self.assertRaises(ValueError,execute,data,grant=other)
        g["diagnosis"]["current"]["expected"]+=1
        self.assertEqual(execute(data,grant=g)["decision"],"HOLD")

    def test_cost(self):
        def rows(at,n,amount,rate):
            return [dict(request=f"{at}-{rate}-{i}",at=at,rate=rate,app="returns",purpose="qa",
                         model="m",nano=amount) for i in range(n)]
        data=dict(base=rows(11,10,2,"common")+rows(11,1,7,"old"),
                  current=rows(21,12,3,"common")+rows(21,1,8,"new"))
        report=execute(data,"COST")
        self.assertEqual(report["deltaNano"],"17")
        fact=report["facts"][0]
        self.assertEqual((fact["volumeNano"],fact["averageNano"]),("4","12"))
        self.assertEqual([f["change"] for f in report["facts"]],["COMMON","ADDED","REMOVED"])
        g=scope(data,"COST")
        self.assertRaises(ValueError,execute,data,grant=dict(g,billing=False))
        data["base"][0]["nano"]=3
        report=execute(data,"COST")
        self.assertEqual(sum(Fraction(f[k]) for f in report["facts"] for k in
                         ("volumeNano","averageNano","scopeNano")),16)
        data["base"][0]["nano"]=None
        report=execute(data,"COST")
        self.assertEqual(report["decision"],"HOLD")
        self.assertEqual(report["windows"]["base"]["unpriced"],1)


if __name__=="__main__":
    main()
