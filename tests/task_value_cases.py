"""从固定账单快照走完整复算，修改数据后重新固定摘要以独立验证语义。"""
import sys
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase, main

sys.path.insert(0, "scripts")
from task_cost_import import versioned
from task_value import run
from v9_evaluation import canonical, digest
from v9_readiness import digest as raw_digest


class Value(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        k = dict(tenant="alpha", app="support", task="t42")
        request = "00000000-0000-4000-8000-000000000042"
        m = dict(project=1, tenant=k["tenant"], app=k["app"], mappingRevision="m1",
                 start=0, end=50, source="orders", cutoff=100, policyRevision="p1", exports={})
        w = dict(schema="task-outcome/1", source="orders", basis="confirmed", start=0, end=50,
                 cutoff=100, tasks=[dict(k, created=1, project=1)], links=[dict(k, request=request, attempt=1)])
        self.data = dict(window=w, usage=[dict(id=request, project=1, basis="confirmed", at=12,
                                              nanoUsd=20, evidence="bill")],
                         outcomes=[dict(k, source="orders", id=str(i), evidence="order", status=status,
                                        version=i, at=i * 10) for i, status in enumerate(("OPEN", "SOLVED"), 1)])
        self.snapshot = dict(manifest=m, data=self.data)
        self.scope = dict(source="support-app", project=1, tenantRef=k["tenant"], app=k["app"], mappingRevision="m1")
        self.spec = dict(schema="task-value/1", definitionRevision="v1", observationSeconds=10,
                         handling=dict(complete=True, source="staff", revision="r1", cutoff=100, rows=[]),
                         finance=dict(revision="f1", evidenceRef="f", toolNano=1, infraNano=2, allocatedNano=3,
                                      laborNanoPerSecond=5, baselineNano=100, investmentNano=10))
        e = dict(self.scope, schema="task-step/1", streamRef="run", taskRef="t42", runRef="run",
                 stepRef="step", parentRef=None, operationRef="op", attempt=1, kind="INFERENCE")
        self.events = [dict(e, eventId="e1", state="STARTED", refs={}, sequence=1, occurredAt=11),
                       dict(e, eventId="e2", state="SUCCEEDED", refs=dict(requestId=request, delivery="DELIVERED"),
                            sequence=2, occurredAt=13)]

    def prepare(self, extra=b"", page_size=500):
        cost = self.snapshot["report"] = versioned(self.snapshot["manifest"], self.data)
        (self.root / "cost").write_text(canonical(self.snapshot))
        prev = None
        through = 0
        for i, start in enumerate(range(0, len(self.events), page_size), 1):
            page = self.root / "steps" / str(i)
            page.mkdir(parents=True, exist_ok=True)
            rows = self.events[start:start + page_size]
            raw = b"".join(canonical(r).encode() + b"\n" for r in rows) + extra
            (page / "events.jsonl").write_bytes(raw)
            header = dict(self.scope, schema="task-steps/1", batchId=str(i), pageNo=i,
                          previousDigest=prev, fromExclusive=through, throughInclusive=through + len(rows),
                          cutoff=100, exportedAt=100, rows=len(rows), eventsDigest=raw_digest(raw))
            (page / "manifest.json").write_text(canonical(header))
            through += len(rows)
            prev = digest(header)
        self.spec.update(snapshot=digest(self.snapshot), version=cost["version"],
                         steps=dict(self.scope, pages=i, count=through, through=through, sha256=prev, cutoff=100))
        (self.root / "spec").write_text(canonical(self.spec))
        return self.root / "spec", self.root / "cost", digest(self.spec), 1

    def check(self):
        return run(*self.prepare())

    def test_import_failures(self):
        from subprocess import CompletedProcess,TimeoutExpired
        from unittest.mock import patch
        from task_value import submit,ImportFailure
        for error,code in ((b"ref=private\nTASK_DB_LOCK\n","TASK_DB_LOCK"),
                           (b"raw error ref=private","TASK_COMMIT_UNKNOWN")):
            with patch("task_value.subprocess.run",return_value=CompletedProcess([],2,b"",error)):
                with self.assertRaises(ImportFailure) as failure:
                    submit({})
                self.assertEqual(str(failure.exception),code)
        with patch("task_value.subprocess.run",side_effect=TimeoutExpired(["java"],35)):
            with self.assertRaisesRegex(ImportFailure,"TASK_COMMIT_UNKNOWN"):
                submit({})

    def test_value(self):
        result = self.check()
        self.assertEqual(result, self.check())
        self.assertEqual((result["roi"], result["aiDirectNano"], result["counts"]["aiOnly"]), ("7.4", "20", 1))
        h = self.spec["handling"]
        h["rows"].append(dict(eventRef="a", taskRef="t42", actorKind="HUMAN", activity="QA",
                              seconds=5, at=11, workerRef="w", workRef="a", evidenceRef="proof"))
        self.assertEqual(self.check()["counts"]["aiOnly"], 1)
        h["rows"][0]["activity"] = "ANSWER"
        result = self.check()
        self.assertEqual((result["roi"], result["counts"]["assistedSolved"], result["usdPerAiOnly"]), ("4.9", 1, None))
        h["complete"] = False
        self.assertIsNone(self.check()["roi"])

    def delivery_sample(self):
        context=dict(self.scope,schema="task-delivery/1",source="messaging")
        receipt=dict(receiptRef="ticket",taskRef="t42",operationRef="op",attempt=1,openVersion=1,closeVersion=2,
                     requestId=self.data["window"]["links"][0]["request"],recipientRef="contact",deliveredAt=14,authorized=True)
        self.spec["delivery"]=dict(context,cutoff=100,rows=[receipt])
        self.data["outcomes"][-1]["evidence"]=digest(dict(context=context,receipt=receipt))
        return context,receipt

    def test_confirmed_delivery(self):
        context,receipt=self.delivery_sample()
        self.prepare()
        self.spec["publication"]=dict(schema="task-publication/2",streamId="00000000-0000-4000-8000-000000000001",
            batchRef="p",sequence=1,fromExclusive=0,throughInclusive=2,previousDigest="0"*64,archiveRef="a",
            pageDigests=[self.spec["steps"]["sha256"]])
        self.assertEqual(self.check()["counts"]["aiOnly"],1)
        receipt["recipientRef"]="other"
        self.assertEqual(self.check()["counts"]["aiOnly"],0)
        receipt["recipientRef"]="contact"
        for change in [dict(authorized=False),dict(openVersion=2),dict(closeVersion=3),dict(operationRef="other"),
                       dict(requestId="other"),dict(deliveredAt=20),dict(deliveredAt=12),dict(attempt=2)]:
            wrong=dict(receipt,**change)
            self.spec["delivery"]["rows"]=[wrong]
            self.data["outcomes"][-1]["evidence"]=digest(dict(context=context,receipt=wrong))
            report=self.check()
            self.assertIn("DELIVERY_UNVERIFIED",report["reasonCodes"])
            self.assertEqual(report["counts"]["matureSolved"],1)
            self.assertEqual(report["counts"]["unattributed"],1)
            self.assertIsNone(report["roi"])
        del self.spec["delivery"]
        self.assertEqual(self.check()["counts"]["aiOnly"],0)

    def test_same_second_order(self):
        context,receipt=self.delivery_sample()
        context["schema"]=self.spec["delivery"]["schema"]="task-delivery/2"
        self.events[0]["occurredAt"]=10
        receipt["deliveredAt"]=20
        order=dict(authority="causal",evidenceRef="p1",positions=[11,12,14,15,16],
                   openEventId="1",closeEventId="2",startDigest=digest(self.events[0]),finishDigest=digest(self.events[1]))
        self.prepare()
        self.spec["publication"]=dict(schema="task-publication/2",streamId="00000000-0000-4000-8000-000000000001",
            batchRef="p",sequence=1,fromExclusive=0,throughInclusive=2,previousDigest="0"*64,archiveRef="a",
            pageDigests=[self.spec["steps"]["sha256"]])

        def evaluate(proof):
            receipt["order"]=proof
            self.data["outcomes"][-1]["evidence"]=digest(dict(context=context,receipt=receipt))
            return self.check()

        good=evaluate(order)
        self.assertEqual((good["calculator"],good["counts"]["aiOnly"]),("episode-4",1))
        for invalid in (None,dict(order,positions=[1,2,3,5,4]),dict(order,positions=[1,2,3,4,4]),
                        dict(order,authority="orders"),dict(order,startDigest="0"*64),dict(order,finishDigest="0"*64),
                        dict(order,openEventId="old"),dict(order,closeEventId="old")):
            report=evaluate(invalid)
            self.assertEqual(report["counts"]["aiOnly"],0)
            self.assertIn("DELIVERY_UNVERIFIED",report["reasonCodes"])
        self.assertRaises(ValueError,evaluate,dict(order,positions=[True,2,3,4,5]))
        receipt["deliveredAt"]=21
        self.assertEqual(evaluate(order)["counts"]["aiOnly"],0)

    def test_delivery_episode(self):
        for when in (20, 35):
            self.events[-1]["occurredAt"] = when
            self.assertEqual(self.check()["counts"]["aiOnly"], 0)
        self.events[-1]["occurredAt"] = 13
        rows = self.data["outcomes"]
        for i, at, state in ((3,25,"REOPENED"),(4,40,"SOLVED")):
            rows.append(dict(rows[-1], id=str(i), version=i, at=at, status=state))
        self.assertEqual(self.check()["counts"]["aiOnly"], 0)
        self.assertIsNone(self.check()["roi"])
        self.events[0]["occurredAt"] = 28
        self.events[-1]["occurredAt"] = 30
        self.data["usage"][0]["at"] = 29
        self.assertEqual(self.check()["counts"]["aiOnly"], 1)

    def test_work_provenance(self):
        rows = self.spec["handling"]["rows"]
        rows.extend(dict(eventRef=k, taskRef="t42", actorKind="HUMAN", activity="ANSWER",
                         seconds=90, at=8, evidenceRef="staff") for k in "ab")
        self.assertIsNone(self.check()["roi"])
        for row in rows:
            row.update(workerRef="p",workRef="work")
        self.assertEqual(self.check()["assistedSeconds"],90)
        rows[1]["workRef"]="other"
        self.assertIn("LABOR_UNVERIFIED",self.check()["reasonCodes"])
        rows[1]["workerRef"]="q"
        self.assertEqual(self.check()["assistedSeconds"],180)
        self.assertEqual(self.check()["roi"],"-82.6")

    def test_revised_labor(self):
        from work_allocation import allocate
        log=self.spec["handling"]
        a=dict(workerRef="w",workRef="a",taskRef="t42",activity="ANSWER",at=10,seconds=60,recordedAt=80,
               revision=1,voided=False,evidenceRef="log")
        b=dict(a,workRef="b",taskRef="other",at=50,seconds=40,recordedAt=90)
        log.update(schema="work-log/2",rows=[a,a],allocations=[])
        self.assertEqual(self.check()["assistedSeconds"],60)
        log["rows"].append(b)
        tasks=dict(t42=1,other=1)
        self.assertIsNone(allocate(log,tasks,100)[2])
        proof=dict(workerRef="w",start=50,end=70,ruleRevision="r1",evidenceRef="split",
                   shares=[dict(workRef=k,revision=1,seconds=10) for k in "ab"])
        log["allocations"].append(proof)
        self.assertEqual(allocate(log,tasks,100)[2],{("t42","ANSWER"):50,("other","ANSWER"):30})
        proof["shares"][0]["seconds"]=11
        self.assertRaises(ValueError,allocate,log,tasks,100)
        log["allocations"].clear()
        log["rows"].append(dict(b,revision=2,voided=True))
        log["rows"].append(dict(a,workRef="rest",at=20,seconds=15,activity="BREAK"))
        self.assertEqual(allocate(log,tasks,100)[2],{("t42","ANSWER"):45})
        log["rows"].append(dict(b,revision=3))
        self.assertRaises(ValueError,allocate,log,tasks,100)

    def test_economics(self):
        from task_economics import CATEGORIES
        f = self.spec["finance"] = dict(schema="task-economics/1",revision="r",evidenceRef="ledger",
            currency="USD",coverage=sorted(CATEGORIES),laborNanoPerSecond=1,investmentNano=10,
            qualityRef="paired",qualityPassed=True,
            cohort=[dict(taskRef="t42",stratum="standard",severity="NONE",evidenceRef="case")],
            controls=[dict(stratum="standard",nanoPerTask=100,evidenceRef="control")],
            lines=[dict(id="a",category="LOSS",nano=90,reverses=None,evidenceRef="claim")])
        self.assertEqual(self.check()["roi"],"-1")
        f["lines"].append(dict(id="b",category="LOSS",nano=20,reverses="a",evidenceRef="credit"))
        r = self.check()
        self.assertEqual((r["roi"],r["actualNano"],r["economics"]["aiOnlyRate"]),("1","90","1"))
        f["lines"][-1]["nano"]=91
        self.assertRaises(ValueError,self.check)
        f["lines"].pop()
        f["cohort"][0]["severity"]="CRITICAL"
        self.assertIsNone(self.check()["roi"])
        f["controls"]=[]
        self.assertIn("CONTROL_MISSING",self.check()["reasonCodes"])
        f["coverage"].remove("SYSTEM")
        self.assertIsNone(self.check()["actualNano"])

    def test_missing(self):
        self.events[-1]["refs"].pop("delivery")
        self.assertEqual(self.check()["counts"]["unknown"], 1)
        self.assertIsNotNone(self.check()["usdPerSolved"])
        self.data["usage"].clear()
        self.assertIsNone(self.check()["usdPerSolved"])
        self.data["outcomes"].append(dict(self.data["outcomes"][-1], id="3", version=3, at=25, status="REOPENED"))
        self.assertEqual(self.check()["counts"]["reopened"], 1)

    def test_invalid(self):
        for patch in (dict(eventId="e1"), dict(sequence=4), dict(attempt=True), dict(parentRef="other"),
                      dict(tenantRef="x"), dict(taskRef="other"), dict(state="STARTED"), dict(prompt="private"),
                      dict(refs=dict(requestId="bad")), dict(refs=dict(delivery="DELIVERED")), dict(sequence=2.0)):
            original = self.events[-1]
            self.events[-1] = dict(original, **patch)
            self.assertRaises(ValueError, self.check)
            self.events[-1] = original
        args = self.prepare()
        self.assertRaises(ValueError, run, *args[:3], 2)
        self.assertRaises(ValueError, run, *args[:2], "wrong", 1)
        self.assertRaises(ValueError, run, *self.prepare(b"trailing"))

    def test_recovery(self):
        end = self.events.pop()
        self.events.append(dict(end, state="UNKNOWN", refs={}, eventId="unknown"))
        self.assertEqual(self.check()["decision"], "HOLD")
        self.events.append(dict(end, sequence=3, occurredAt=15))
        self.assertRaises(ValueError,self.check)
        receipt=dict(source="gateway", taskRef="t42",runRef="run",stepRef="step",attempt=1,
                     operationRef="op",unknownEventId="unknown",finalEventId="e2",state="SUCCEEDED",evidenceRef="domain")
        for patch in (dict(attempt=2),dict(source="support-app"),dict(unknownEventId="other"),dict(state="FAILED")):
            self.spec["receipts"]=[dict(receipt,**patch)]
            self.assertRaises(ValueError,self.check)
        self.spec["receipts"]=[receipt]
        self.assertEqual(self.check()["counts"]["aiOnly"],1)
        self.events[-1]["refs"].pop("delivery")
        self.assertEqual(self.check()["decision"],"HOLD")

    def test_delta_restart(self):
        from task_steps import StepProjection,project
        from copy import deepcopy
        start,end=self.events
        tasks={"t42":1}
        proof=dict(source="gateway",taskRef="t42",runRef="run",stepRef="step",attempt=1,
                   operationRef="op",unknownEventId="unknown",finalEventId="e2",state="SUCCEEDED",evidenceRef="d")
        examples=[
            ([start,dict(end,state="UNKNOWN",refs={},eventId="unknown"),dict(end,sequence=3)], [proof]),
            ([start,dict(end,state="FAILED",refs={}),
              dict(start,sequence=3,eventId="retry",attempt=2,occurredAt=14),
              dict(end,sequence=4,eventId="done",attempt=2,occurredAt=15)],[]),
            ([start,dict(start,stepRef="child",parentRef="step",eventId="c1",sequence=2,operationRef="child"),
              dict(end,stepRef="child",parentRef="step",eventId="c2",sequence=3,operationRef="child"),
              dict(end,sequence=4)],[])
        ]
        for rows,proofs in examples:
            expected=project(rows,tasks,proofs)
            for boundary in range(1,len(rows)+1):
                delta=StepProjection(tasks,proofs).page(rows[:boundary],1,"pin")
                restored=StepProjection(tasks,proofs)
                self.assertRaises(ValueError,restored.restore,delta,1,"other",digest(delta))
                restored.restore(deepcopy(delta),1,"pin",digest(delta))
                restored.apply(rows[boundary:])
                self.assertEqual(restored.finish(),expected)
        active=StepProjection(tasks)
        active.apply([start])
        self.assertRaises(ValueError,active.apply,[dict(end,operationRef="different")])

    def test_pages(self):
        for i in range(3, 502):
            self.events.append(dict(self.events[0], sequence=i, eventId=str(i), stepRef=str(i), operationRef=str(i)))
        args = self.prepare()
        self.assertEqual(run(*args)["counts"]["steps"], 500)
        first = self.root / "steps/1/manifest.json"
        first.write_bytes(first.read_bytes() + b" ")
        self.assertRaises(ValueError, run, *args)
        first.unlink()
        self.assertRaises(ValueError, run, *args)


if __name__ == "__main__":
    main()
