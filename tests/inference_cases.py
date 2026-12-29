"""使用两次历史实付测量验证动态临界点，使用合成流量验证统计边界。"""
from decimal import Decimal
import json
from pathlib import Path
import sys
from unittest import TestCase, main

sys.path.insert(0, "scripts")
from inference_review import context, engine, eligibility


class Measurements(TestCase):
    def test_context(self):
        for name, n in (("server-context", 2), ("server-context-recheck", 10)):
            data = json.loads(Path("docs/results", name+".json").read_text(), parse_float=Decimal)
            full, build, first, reuse = [int(d*10**9) for d in data["usd"][4:8]]
            base = dict(strategy="FULL", scope="s", expires=30, refs=["system","a","b","ask"], tokens=20,
                        bytes=200, setupNano=0, firstNano=full, reuseNano=full, extraMs=0, qualityApproved=True)
            summary = dict(base, strategy="SUMMARY", tokens=10, bytes=100, setupNano=build, firstNano=first,
                           reuseNano=reuse, refs=["system","ask","summary"])
            m = dict(schema="context-plan/1", scope="s", now=10, remainingMs=50, remainingNano=10**10,
                     modelLimit=30, outputReserve=10, hardBytes=300, expectedUses=n-1, required=["system","ask"],
                     pairs=[["a","b"]], candidates=[base, summary])
            self.assertEqual(context(m)["strategy"], "FULL")
            m["expectedUses"] = n
            self.assertEqual(context(m)["strategy"], "SUMMARY")
            m["hardBytes"] = 150
            for patch, reason in ((dict(scope="other"), "SCOPE"), (dict(expires=10), "SCOPE"),
                                  (dict(refs=["system","a","ask"]), "FACT_GAP"), (dict(refs=["ask"]), "FACT_GAP"),
                                  (dict(extraMs=50), "BUDGET"), (dict(qualityApproved=False), "QUALITY")):
                result = context(dict(m, candidates=[base, dict(summary, **patch)]))
                self.assertEqual(result["decision"], "HOLD")
                self.assertEqual(result["rejected"]["SUMMARY"], reason)

    def test_routing(self):
        r = dict(id="a", project=1, pair=["a","b"], auto=True, explicit=False, approvedPair=True, inBucket=True,
                 tool=False, structured=False, stream=False, highRisk=False, compatible=True, category="Java",
                 strongNano=10, economyNano=3, qualityEvidence=True)
        m = dict(schema="route-coverage/1", project=1, pair=r["pair"], cutoff=10, expires=11,
                 rows=[r, dict(r, id="b", explicit=True, tool=True), dict(r, id="c", strongNano=None)])
        result = eligibility(m)
        self.assertEqual((result["eligible"], result["upperNano"], result["pricedShare"]), (1, "7", "0.5"))
        self.assertEqual(result["excluded"], {"UNPRICED": 1, "FIXED": 1})
        self.assertEqual(eligibility(dict(m, cutoff=11))["decision"], "HOLD")
        self.assertRaises(ValueError, eligibility, dict(m, rows=[r,r]))

    def test_engine(self):
        s = dict(ordinal=1, tenant="t", status="OK", correct=True, firstUs=10, totalUs=35, lastTokenUs=30, tokens=3)
        m = dict(schema="engine-samples/1", run="r", dataset="d", config="c", intervalUs=1000000, firstLimitUs=10,
                 totalLimitUs=50, tpotLimitUs=10, costNano=300, samples=[s, dict(s, ordinal=2, tenant="x", correct=False)])
        result = engine(m)
        self.assertEqual(result["latency"]["tpotUs"]["95"], "10")
        self.assertEqual((result["goodPerSecond"], result["worstTenantShare"], result["nanoPerMillion"]), ("1","0","100000000"))
        for patch in (dict(tokens=1), dict(lastTokenUs=None)):
            result = engine(dict(m, samples=[dict(s, **patch)]))
            self.assertEqual(result["decision"], "HOLD")
            self.assertIsNone(result["nanoPerMillion"])


if __name__ == "__main__":
    main()
