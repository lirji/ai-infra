"""分母分开核对，含重启后重号、早拒、未计价和部分同题对照。"""
import sys
import unittest
sys.path.insert(0, "scripts")
from expansion_review import analyze, digest


def sample(n=1000):
    segments = {}
    plan = dict(project=7, app="app", strong="s", economy="e", policyRevision="p",
                priceRevision="v", artifact="a"*64, featureVersion=1, start=1, end=10,
                expires=99, seed="fixed", segments=segments)
    data = dict(arrivals=[], decisions=[], meters=[], pairs=[])
    for i in range(n):
        part = str(i//500)
        count = segments.setdefault(part, dict(arrivals=0, decisions=0, meters=0, pairs=0))
        key = dict(segment=part, request=str(i%500))
        question = digest(i)
        early = i == 999
        cost = 3 if i < 200 else 6 if i < 605 else 0 if early else 5
        count["arrivals"] += 1
        data["arrivals"].append(dict(key, at=3, question=question, early=early))
        count["meters"] += 1
        data["meters"].append(dict(key, nano=cost))
        if early:
            continue
        log = dict(route="s", calls=1, input=1, output=1, nano=cost)
        count["decisions"] += 1
        data["decisions"].append(dict(key, reason="eligible" if i<200 else "fixed",
             additional=[] if i<200 else ["risk"], suggestion="e" if i<200 else None, off=log, on=log.copy()))
        if i<120:
            def arm(name, price):
                return dict(ref=name+str(i), model=name, correct=True, cited=True, refusalOK=True, nano=price, ms=3)
            data["pairs"].append(dict(key, question=question, family=str(i//3), risk="LOW",
                                      strong=arm("s",3), economy=arm("e",1)))
            count["pairs"] += 1
    data["planDigest"] = digest(plan)
    return data, dict(routePlan=plan, project=7, expires=90)


def check(data, grant):
    return analyze("route-coverage/2", data, grant, 11)


class Coverage(unittest.TestCase):
    def test_partial(self):
        r = check(*sample())
        self.assertEqual((r["share"],r["pricedShare"],r["pairedShare"]), ("0.2","0.12","0.6"))
        self.assertEqual((r["early"],r["observed"],r["metered"]),(1,999,1000))
        self.assertEqual(r["first"],dict(eligible=200,fixed=799))
        self.assertEqual(r["comparison"]["upperNano"],"240")
        self.assertEqual(r["comparison"]["families"],40)

    def test_segment_accounting(self):
        from route_audit import REASONS
        data,grant=sample()
        for i,reason in enumerate(REASONS[1:],200):
            data["decisions"][i].update(reason=reason,additional=[])
        # 第一段缺价，第二段同一编号缺计量，早拒仍属于总入口。
        data["meters"][0]["nano"]=None
        data["meters"].pop(500)
        for n in (0,500):
            for arm in ("on","off"):
                data["decisions"][n][arm]["nano"]=None
        self.assertRaises(ValueError,check,data,grant)
        grant["routePlan"]["segments"]["1"]["meters"]-=1
        data["planDigest"]=digest(grant["routePlan"])
        result=check(data,grant)
        self.assertEqual(set(result["first"]),set(REASONS))
        self.assertEqual((result["decision"],result["unknown"]),("HOLD",2))
        first,second=result["segments"]["0"],result["segments"]["1"]
        for segment in (first,second):
            self.assertEqual(segment["total"],segment["early"]+sum(segment["first"].values()))
        self.assertEqual((first["missingPrice"],first["missingMeter"],first["unpaired"]),(1,0,80))
        self.assertEqual((second["missingPrice"],second["missingMeter"],second["early"]),(0,1,1))
        self.assertEqual(result["comparison"]["upperNano"],"240")
        data["pairs"].clear()
        grant["routePlan"]["segments"]["0"]["pairs"]=0
        data["planDigest"]=digest(grant["routePlan"])
        result=check(data,grant)
        self.assertEqual(result["comparison"]["upperNano"],"0")
        self.assertEqual(result["segments"]["0"]["unpaired"],200)

    def test_prerequisites(self):
        data,grant=sample(120)
        for i,pair in enumerate(data["pairs"]):
            pair.update(family=str(i))
            pair["strong"]["correct"]=i%2==0
        data["pairs"][0]["risk"]="CRITICAL"
        self.assertEqual(check(data,grant)["decision"],"REVIEW")
        for pair in data["pairs"]:
            pair["economy"]["ms"]=4
            pair["economy"]["nano"]=7
        r=check(data,grant)
        self.assertEqual(r["decision"],"HOLD")
        self.assertFalse(r["comparison"]["gates"]["latency"])
        self.assertFalse(r["comparison"]["gates"]["savings"])

    def test_integrity(self):
        for change in (lambda d:d["pairs"].pop(),lambda d:d["arrivals"].reverse() or d["arrivals"][0].update(request="0"),
                       lambda d:d["pairs"][0].update(question=digest(99)),
                       lambda d:d["decisions"][0].update(reason="fixed", suggestion=None),
                       lambda d:d["meters"][0].update(nano=True),lambda d:d.update(planDigest=digest("old"))):
            data, grant = sample(3)
            change(data)
            self.assertRaises(ValueError,check,data,grant)

    def test_shadow_and_critical(self):
        data, grant = sample(2)
        data["decisions"][0]["off"].update(route="e",calls=2,input=2,output=3,nano=9)
        r = check(data,grant)
        self.assertEqual((r["decision"],len(r["changed"])),("HOLD",5))
        data, grant = sample(2)
        data["pairs"][0].update(risk="CRITICAL")
        data["pairs"][0]["economy"]["cited"]=False
        self.assertEqual(check(data,grant)["decision"],"HOLD")

    def test_unpriced(self):
        data, grant = sample(1)
        data["meters"].clear()
        grant["routePlan"]["segments"]["0"]["meters"]=0
        data["planDigest"]=digest(grant["routePlan"])
        for k in ("off","on"):
            data["decisions"][0][k]["nano"]=None
        r=check(data,grant)
        self.assertEqual((r["decision"],r["unknown"],r["pricedShare"]),("HOLD",1,None))


if __name__ == "__main__":
    unittest.main()
