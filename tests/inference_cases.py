"""使用两次历史实付测量验证动态临界点，使用合成流量验证统计边界。"""
from decimal import Decimal
import json
from pathlib import Path
import sys
from unittest import TestCase, main

sys.path.insert(0, "scripts")
from inference_review import context, engine, eligibility


class Measurements(TestCase):
    def test_assembly(self):
        from context_blocks import assemble,digest
        from expansion_review import analyze,raw_digest
        def block(kind,role,**extras):
            return dict(id=kind,kind=kind,required=False,sourceRevision="v1",dependsOn=[],
                        message=dict(role=role,content=kind,**extras))
        blocks=[block("SYSTEM","system"),block("HISTORY","user"),
                block("TOOL_CALL","assistant",tool_calls=[dict(id="c")]),
                block("TOOL_RESULT","tool",tool_call_id="c"),block("NEGATION","user"),
                block("SUMMARY","assistant"),block("QUESTION","user")]
        blocks[-1]["dependsOn"]=["TOOL_RESULT"]
        base=dict(strategy="FULL",include=[],firstNano=10,reuseNano=10,setupNano=0,extraMs=0,qualityApproved=True)
        summary=dict(base,strategy="SUMMARY",include=["SUMMARY"],firstNano=6,reuseNano=4,setupNano=18)
        data=dict(scope="scope",revision=1,blocks=blocks,options=[base,summary],tools=[dict(name="tool")])
        grant=dict(scope="scope",revision=1,model="m",tokenizer="t1",expires=50,modelLimit=4000,hardBytes=4096,
                   remainingNano=1000,remainingMs=200,outputReserve=200,reuseSamples=30,expectedUses=4,
                   sources={b["id"]:digest(b) for b in blocks})
        counts={}
        def measure(tokenizer,body):
            self.assertEqual(tokenizer,"t1")
            self.assertEqual(json.loads(body)["tools"],data["tools"])
            counts[raw_digest(body)]=len(body)
            return len(body)
        result,body=assemble(data,lambda:grant,measure,10)
        self.assertEqual(result["strategy"],"SUMMARY")
        self.assertEqual(result["expectedNano"],"36")
        short,_=assemble(data,lambda:dict(grant,expectedUses=3),measure,10)
        self.assertEqual((short["strategy"],short["expectedNano"]),("FULL","30"))
        only,_=assemble(dict(data,options=[summary]),lambda:dict(grant,expectedUses=3),measure,10)
        self.assertEqual(only["expectedNano"],"32")
        self.assertEqual(result["keptRefs"],["SYSTEM","TOOL_CALL","TOOL_RESULT","NEGATION","SUMMARY","QUESTION"])
        self.assertEqual(result["requestBytes"],len(body))
        self.assertEqual(analyze("context-blocks",data,dict(context=grant,measurements={"t1":counts}),10),result)
        current=iter([grant,dict(grant,revision=2)])
        self.assertRaises(PermissionError,assemble,data,current.__next__,measure,10)
        self.assertEqual(assemble(data,lambda:dict(grant,reuseSamples=0),measure,10)[0]["strategy"],"FULL")
        self.assertIsNone(assemble(data,lambda:dict(grant,modelLimit=201),measure,10)[1])
        blocks[3]["message"]["tool_call_id"]="different"
        self.assertRaises(ValueError,assemble,data,lambda:grant,measure,10)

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
