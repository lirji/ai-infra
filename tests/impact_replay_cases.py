"""旧订单保持原规则，新订单按新规则。历史模式只核已有两侧输出。"""
import sys
from copy import deepcopy
from unittest import TestCase,main
from unittest.mock import patch
sys.path.insert(0,"scripts")
from refund_fixture import SCOPE,SWITCH,rule
from impact_replay import replay
from v9_evaluation import digest


def fixture(mode):
    old,a=rule("old",7,0,SWITCH)
    old_all,_=rule("old",7,0,SWITCH+2000000)
    new,b=rule("new",14,SWITCH,SWITCH+2000000)
    registries=dict(base=[old_all],candidate=[old,new])
    left,right=[dict(kind="policy",ref="returns",version=digest(v)) for v in registries.values()]
    target=dict(kind="case",ref="T02",version="1")
    index=dict(assets=[left,right,target],count=1,expectedCases=["T02","T03"],
               edges=[dict(source=digest(left),consumer=digest(target))])
    base=dict(model="local",prompt="constant",policy=digest(left))
    cases=dict(T02=dict(base="EXPIRED",candidate="ELIGIBLE"),T03=dict(base="EXPIRED",candidate="EXPIRED"))
    plan=dict(schema="impact-plan/2",mode=mode,changes=["policy"],index=index,complete=True,
              base=base,candidate=dict(base,policy=digest(right)),cases=cases)
    config=dict(isolation=2,origin={"TRACE":"HISTORY","PAIRED":"REDACTED","SANDBOX":"SYNTHETIC"}[mode],
                view="v1",seed=1,maxCases=2,maxSearches=0 if mode=="TRACE" else 8,expires=200)
    inputs={}
    for key,expected in cases.items():
        paid=SWITCH if key=="T02" else SWITCH-1
        if mode=="TRACE":
            inputs[key]={s:dict(assets=digest(plan[s]),outcome=v,writes=0) for s,v in expected.items()}
        else:
            hits=b if key=="T02" else a
            inputs[key]=dict(order=dict(SCOPE,paid=paid,requested=paid+9*86400,custom=False,allowed=True,
                intent="RETURN_ELIGIBILITY",tokenBudget=16,maxCandidates=4),
                rounds=dict(base=[[a[0]],[a[1]]],candidate=[[hits[0]],[hits[1]]]))
    data=dict(inputs=inputs,registries=None if mode=="TRACE" else registries)
    return data,dict(replay=config,impactPlan=plan,project=1,expires=100,inputDigest=digest(data))


class Replay(TestCase):
    def test_modes(self):
        for mode in ("TRACE","SANDBOX","PAIRED"):
            data,g=fixture(mode)
            result=replay(data,g,lambda:g,lambda:1)
            self.assertEqual(result["decision"],"REVIEW")
            self.assertEqual(result["cases"]["T02"]["verdict"],"EXPECTED_CHANGE")
            self.assertEqual(result["cases"]["T03"]["verdict"],"UNCHANGED")
            self.assertEqual(result["searches"],0 if mode=="TRACE" else 8)
            self.assertEqual(result["writes"],0)

    @staticmethod
    def expanded(mode,reason):
        data,g=fixture(mode)
        plan=g["impactPlan"]
        index=plan["index"]
        root=plan["base"]["policy"]
        if reason=="TRUNCATED":
            for i in range(7):
                node=dict(kind="template",ref=str(i),version="1")
                index["assets"].append(node)
                index["edges"].append(dict(source=root,consumer=digest(node)))
                root=digest(node)
        elif reason=="UNKNOWN_REFERENCE":
            index["edges"].append(dict(source=root,consumer=digest("missing")))
        elif reason=="CASE_GAP":
            index["expectedCases"].append("T04")
        elif reason=="NO_HISTORY":
            index["edges"]=[]
        index["count"]=len(index["edges"])+int(reason=="EDGE_GAP")
        data["inputs"]["T04"]=deepcopy(data["inputs"]["T03"])
        g.update(app="shop",inputDigest=digest(data),applicationRegression=dict(project=1,app="shop",
                 revision=4,plan=digest(plan),count=3,cases=dict(plan["cases"],T04=plan["cases"]["T03"])))
        g["replay"].update(maxCases=3,maxSearches=0 if mode=="TRACE" else 12)
        return data,g

    def test_full_application(self):
        for reason in ("TRUNCATED","UNKNOWN_REFERENCE","EDGE_GAP","NO_HISTORY","CASE_GAP"):
            for mode in ("TRACE","SANDBOX","PAIRED"):
                data,g=self.expanded(mode,reason)
                frozen=digest(g)
                result=replay(data,g,lambda:g,lambda:1)
                self.assertEqual(result["decision"],"HOLD")
                self.assertIn(reason,result["coverage"]["reasons"])
                self.assertEqual(result["cases"]["T04"]["verdict"],"UNCHANGED")
                self.assertEqual(result["searches"],g["replay"]["maxSearches"])
                self.assertEqual(digest(g),frozen)

    def test_edge_limit(self):
        data,g=self.expanded("TRACE","EDGE_GAP")
        plan=g["impactPlan"]
        index=plan["index"]
        for i in range(10000):
            node=dict(kind="template",ref=str(i),version="1")
            index["assets"].append(node)
            index["edges"].append(dict(source=plan["base"]["policy"],consumer=digest(node)))
        index["count"]=len(index["edges"])
        g["applicationRegression"]["plan"]=digest(plan)
        result=replay(data,g,lambda:g,lambda:1)
        self.assertEqual(result["coverage"]["examined"],10000)
        self.assertIn("TRUNCATED",result["coverage"]["reasons"])
        self.assertEqual(result["decision"],"HOLD")
        self.assertIn("T04",result["cases"])

    def test_reject_before_running(self):
        data,g=self.expanded("SANDBOX","EDGE_GAP")
        registry=g["applicationRegression"]
        for row,change in (("applicationRegression",dict(app="elsewhere")),("applicationRegression",dict(project=2)),
                           ("applicationRegression",dict(plan="stale")),("applicationRegression",dict(count=2)),
                           ("applicationRegression",dict(cases=dict(registry["cases"],T02=registry["cases"]["T03"]))),
                           ("replay",dict(maxCases=2)),("replay",dict(maxSearches=11))):
            other=deepcopy(g)
            other[row].update(change)
            with patch("impact_replay.evaluate",side_effect=AssertionError):
                self.assertRaises(ValueError,replay,data,other,lambda:other,lambda:1)
        del data["inputs"]["T04"]
        self.assertRaises(ValueError,replay,data,g,lambda:g,lambda:1)

    def test_history(self):
        data,g=fixture("TRACE")
        with patch("impact_replay.evaluate",side_effect=AssertionError):
            data["inputs"]["T02"]["candidate"]=None
            self.assertEqual(replay(data,g,lambda:g,lambda:1)["reason"],"MISSING_HISTORY")
            data["inputs"]["T02"]["candidate"]=dict(assets="x",writes=1,outcome="eligible")
            self.assertRaises(ValueError,replay,data,g,lambda:g,lambda:1)

    def test_stop(self):
        data,g=fixture("PAIRED")
        changes=iter([g,g,g])
        self.assertRaises(PermissionError,replay,data,g,lambda:next(changes,{}),lambda:1)
        self.assertRaises(PermissionError,replay,data,g,lambda:g,lambda:100)
        for patch in (dict(isolation=1),dict(origin="RAW"),dict(maxSearches=7)):
            other=dict(g,replay=dict(g["replay"],**patch))
            self.assertRaises(ValueError,replay,data,other,lambda:other,lambda:1)
        g["impactPlan"]["index"]["count"]=2
        self.assertRaises(ValueError,replay,data,g,lambda:g,lambda:1)


if __name__=="__main__":
    main()
