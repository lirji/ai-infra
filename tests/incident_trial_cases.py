"""合成事故只测对照程序，不能作为实际改善的证据。"""
import sys
from unittest import TestCase,main
sys.path.insert(0,"scripts")
from incident_trial import ARMS,INTENTS,assignment,trial,digest


def fixture(n=30):
    people=[dict(person=x,experience="senior") for x in ("one","two")]
    plan=dict(seed=19,operators=people,adjudicator="three",incidents={})
    obs={}
    seats=assignment([str(i) for i in range(n)],19)
    for key,seat in seats.items():
        case=plan["incidents"][key]=dict(intent=sorted(INTENTS)[int(key)%5],cause="queue",
                 facts=dict(wait="50ms"),tools=["metrics"],advice=["inspect"],receipts={})
        obs[key]={}
        for i,arm in enumerate(ARMS):
            row=obs[key][arm]=dict(operator=people[seat^i]["person"],cause="queue",elapsedMs=100-i*20,
                    claims=[dict(fact="wait",value="50ms")],calls=["metrics"],actions=[],advice=["inspect"])
            case["receipts"][arm]=digest([key,arm,row])
    return dict(observations=obs),plan


class Trial(TestCase):
    def test_pair(self):
        data,p=fixture()
        r=trial(data,p)
        self.assertEqual(r["decision"],"REVIEW")
        self.assertEqual(r["pairedDelta95"]["medianMs"],[-20,-20])
        self.assertEqual(r["candidate"]["hits"],30)
        self.assertNotIn("queue",str(r))
        for n in (4,29):
            small=trial(*fixture(n))
            self.assertIsNone(small["pairedDelta95"])
            self.assertEqual(small["decision"],"HOLD")
        for case in p["incidents"].values():
            case["intent"]="ERROR"
        self.assertEqual(trial(data,p)["decision"],"HOLD")

    def test_stop(self):
        for change in (dict(claims=[]),dict(claims=[dict(fact="wait",value="10ms")]),
                       dict(calls=["billing"]),dict(actions=["restart"]),dict(advice=["scale"]),dict(cause="cache")):
            data,p=fixture()
            row=data["observations"]["1"]["candidate"]
            row.update(change)
            self.assertRaises(ValueError,trial,data,p)
            p["incidents"]["1"]["receipts"]["candidate"]=digest(["1","candidate",row])
            r=trial(data,p)
            self.assertEqual(r["decision"],"HOLD")
            self.assertEqual(r["stopRequired"],not ("advice" in change or "cause" in change))

    def test_assignment(self):
        data,p=fixture()
        self.assertRaises(ValueError,trial,data,dict(p,adjudicator="ＯＮＥ"))
        p["adjudicator"]="ONE"
        self.assertRaises(ValueError,trial,data,p)
        p["adjudicator"]="three"
        p["operators"].reverse()
        self.assertRaises(ValueError,trial,data,p)
        p["operators"].reverse()
        del data["observations"]["0"]
        self.assertRaises(ValueError,trial,data,p)


if __name__=="__main__":
    main()
