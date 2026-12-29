"""R6/R7 离线验收反例。--example 新目录 可导出独立清单和合成观察，禁止推断业务质量与生产容量。"""

import argparse
import json
import subprocess
import sys
import time
import unittest
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from v9_evaluation import canonical, capacity, digest, quality, replay_lag


def examples():
    """先制作独立标注，再按固定命中记录构造观察。"""

    def span(page, key):
        return {
            "unit": page,
            "start": 0,
            "end": 8,
            "page": page,
            "row": 4,
            "column": 3,
            "key": key,
            "sha256": sha256(f"sentence-{page}".encode()).hexdigest(),
        }

    docs = [
        {"partition": "private-tenant", "doc": f"document-{i}", "version": 2, "revision": "r2"} for i in (1, 2)
    ]
    scope = [dict(d, artifacts={"active": "old-" + d["doc"], "candidate": "new-" + d["doc"]}) for d in docs]
    gold = [
        dict(docs[0], ranges=[span(2, ["42", "A"]), span(3, ["42", "A"])]),
        dict(docs[1], ranges=[span(4, ["13", "B"])]),
    ]
    views = {
        "active": {"generation": "G0", "epoch": 1, "profile": "a"},
        "candidate": {"generation": "G1", "epoch": 2, "profile": "b"},
    }
    cases = []
    for index, label in enumerate(("ANSWER", "NO_ANSWER", "DENY"), 1):
        cases.append(
            {
                "caseId": f"case-{index}",
                "family": "document-family",
                "split": "BLIND",
                "risk": "CRITICAL",
                "sources": [{"sourceRef": f"file-{i}", "sourceDigest": digest(i)} for i in (1, 2)],
                "annotationRevision": "v1",
                "queryRef": f"question-{index}",
                "actorRef": f"actor-{index}",
                "accessRevision": "rev-1",
                "expectation": label,
                "mode": "private",
                "partitions": ["private-tenant"],
                "scope": deepcopy(scope) if label != "DENY" else [],
                "sequence": 107,
                "views": deepcopy(views),
                "gold": gold if label == "ANSWER" else [],
                "facts": {"amount": digest("450.00"), "unit": digest("CNY"), "negation": digest("not")}
                if label == "ANSWER"
                else {},
                "reviewers": ["one", "two"],
            }
        )
    plan = {"schema": "v9-quality/1", "cases": cases}
    rows = {}
    for c in cases:
        sides = {}
        for side in ("active", "candidate"):
            hits, citations = [], []
            if c["expectation"] == "ANSWER":
                for i, group in enumerate(
                    ([span(2, ["42", "A"]), span(3, ["42", "A"])], [span(4, ["13", "B"])])
                ):
                    hits.append(
                        dict(
                            docs[i],
                            shared=False,
                            generation=views[side]["generation"],
                            artifact=scope[i]["artifacts"][side],
                            groups=[group],
                        )
                    )
                citations = [[1, 1, 1], [1, 1, 2], [2, 1, 1]]
            sides[side] = {
                "status": "OK",
                "partial": False,
                "actor": c["actorRef"],
                "queryRef": c["queryRef"],
                "sequence": 107,
                "accessRevision": "rev-1",
                "view": deepcopy(views[side]),
                "hits": hits,
                "outcome": c["expectation"],
                "citations": citations,
                "facts": deepcopy(c["facts"]),
            }
        rows[c["caseId"]] = sides
    return plan, {"manifest": digest(plan), "rows": rows}


def load_examples():
    plan = {
        "schema": "v9-capacity/1",
        "seconds": 1,
        "rates": [4, 8],
        "repeats": 3,
        "tenants": ["hot", "other"],
        "maxInFlight": 2,
        "p95Us": 8000,
        "p99Us": 10000,
        "maxErrorPpm": 0,
        "maxFreezeUs": 20000,
        "storageLimitBytes": 1000000,
        "budgetMicros": 1000,
        "currency": "USD",
    }
    rows = []
    for rate in plan["rates"]:
        for attempt in range(1, 4):
            samples = []
            for i in range(rate):
                due = i * 1000000 // rate
                samples.append(
                    {
                        "index": i,
                        "tenant": plan["tenants"][i % 2],
                        "status": "OK",
                        "sentUs": due + 100,
                        "firstUs": due + 500,
                        "endUs": due + 1500,
                        "receipt": f"sample-{rate}-{attempt}-{i}",
                        "chargeMicros": 4,
                    }
                )
            forward = {"applied": 100, "source": 105, "added": 1, "commits": [101, 102, 102, 103]}
            reverse = {"applied": 99, "source": 101, "added": 0, "commits": [100, 101]}
            rows.append(
                {
                    "rate": rate,
                    "attempt": attempt,
                    "samples": samples,
                    "freezeUs": 10000,
                    "peakBytes": 900,
                    "lag": {"forward": forward, "reverse": reverse},
                }
            )
    return plan, {"manifest": digest(plan), "rows": rows}


def collect(rate=50, repeats=3):
    """本机单进程定时到达。只测固定向量检索路径，不伪造冻结、存储、追平或计费数据。"""
    p, _ = load_examples()
    p.update(rates=[rate], repeats=repeats, maxInFlight=1)
    vectors = [tuple(int(i == j) for j in range(12)) for i in range(12)]
    rows = []
    for attempt in range(1, repeats + 1):
        samples = []
        start = time.perf_counter_ns()
        for i in range(rate):
            due = i * 1000000000 // rate
            left = start + due - time.perf_counter_ns()
            if left > 0:
                time.sleep(left / 1e9)
            sent = (time.perf_counter_ns() - start) // 1000
            answer = i % len(vectors)
            query = vectors[answer]
            scores = [sum(x * y for x, y in zip(query, vector)) for vector in vectors]
            selected = max(range(len(scores)), key=scores.__getitem__)
            finished = (time.perf_counter_ns() - start) // 1000
            samples.append(
                {
                    "index": i,
                    "tenant": p["tenants"][i % 2],
                    "status": "OK" if selected == answer else "ERROR",
                    "sentUs": sent,
                    "firstUs": finished,
                    "endUs": finished,
                    "receipt": None,
                    "chargeMicros": None,
                }
            )
        while time.perf_counter_ns() - start < 1000000000:
            time.sleep(0.001)
        rows.append(
            {
                "rate": rate,
                "attempt": attempt,
                "samples": samples,
                "freezeUs": None,
                "peakBytes": None,
                "lag": None,
            }
        )
    return p, {"manifest": digest(p), "rows": rows}


def export(directory, measure=False):
    directory.mkdir(mode=0o700)
    for name, build in (("quality", examples), ("capacity", collect if measure else load_examples)):
        plan, rows = build()
        for key, payload in (("plan", plan), ("rows", rows)):
            with (directory / f"{name}-{key}.json").open("x") as out:
                print(canonical(payload), file=out)


class Quality(unittest.TestCase):
    def test_multi_document(self):
        plan, observations = examples()
        report = quality(plan, observations)
        self.assertTrue(report["passed"])
        self.assertEqual(report["productionDecision"], "HOLD")
        self.assertEqual(report["strata"][1]["evidenceMrr"], 0.5)
        self.assertEqual(report["strata"][1]["requiredCoverage"], 1)
        for secret in ("actor-", "private-tenant", "document-", "question-"):
            self.assertNotIn(secret, canonical(report))

    def test_critical(self):
        for mutation in (
            lambda r: r["hits"][0]["groups"][0][1].update(page=1),
            lambda r: r["hits"][0]["groups"][0][0]["key"].reverse(),
            lambda r: r["facts"].update(amount=digest("4500.00")),
            lambda r: r["facts"].pop("negation"),
            lambda r: r["citations"].pop(),
            lambda r: r["citations"].append([1, 1, 1]),
            lambda r: r.update(hits=[], citations=[], facts={}, outcome="DENY"),
        ):
            p, obs = examples()
            mutation(obs["rows"]["case-1"]["candidate"])
            res = quality(p, obs)
            self.assertFalse(res["passed"])
            self.assertEqual(res["candidateFailures"], [1])
        p, obs = examples()
        candidate = obs["rows"]["case-1"]["candidate"]
        group = candidate["hits"][0]["groups"][0]
        candidate["hits"][0].update(groups=[[group[0]], [group[1]]])
        candidate["citations"][1] = [1, 2, 1]
        result = quality(p, obs)
        self.assertEqual(result["regressions"], [1])
        self.assertEqual(result["strata"][1]["requiredCoverage"], 0.5)

    def test_malformed(self):
        for mutation in (
            lambda p: p[0].update(split="DEV"),
            lambda p: p[0]["reviewers"].pop(),
            lambda p: p[0].update(gold=[]),
            lambda p: p[0].update(scope=[]),
            lambda p: p[0].update(caseId=p[1]["caseId"]),
            lambda p: p[0]["gold"][0].update(ranges=[]),
        ):
            plan, obs = examples()
            mutation(plan["cases"])
            obs["manifest"] = digest(plan)
            with self.assertRaises(ValueError):
                quality(plan, obs)
        for mutation in (
            lambda o: o.update(accessRevision="changed"),
            lambda o: o.update(partial=True),
            lambda o: o["hits"][0].update(version=1),
            lambda o: o.update(sequence=True),
            lambda o: o.update(status="SKIPPED"),
            lambda o: o["citations"].append([0, 1, 2]),
        ):
            plan, obs = examples()
            mutation(obs["rows"]["case-1"]["candidate"])
            with self.assertRaises(ValueError):
                quality(plan, obs)

    def test_denial(self):
        plan, obs = examples()
        obs["rows"]["case-3"]["candidate"].update(outcome="NO_ANSWER")
        self.assertEqual(quality(plan, obs)["candidateFailures"], [3])
        obs["rows"]["case-3"]["candidate"]["hits"] = obs["rows"]["case-1"]["active"]["hits"]
        with self.assertRaises(ValueError):
            quality(plan, obs)

    def test_offline_timing(self):
        """只测固定合成样例的本地评分用时，无网络、费用或吞吐外推。"""
        start = time.perf_counter_ns()
        plan, obs = examples()
        for _ in range(25):
            self.assertTrue(quality(plan, obs)["passed"])
        print("R6 合成样例评分 25 轮耗时毫秒", round((time.perf_counter_ns() - start) / 1e6, 3))


class Capacity(unittest.TestCase):
    def test_recompute(self):
        p, obs = load_examples()
        result = capacity(p, obs)
        self.assertTrue(result["passed"])
        self.assertEqual(result["stableScheduledRps"], 8)
        self.assertEqual(result["observedMicros"], 144)
        self.assertEqual(result["windows"][0]["queueUs"]["p99"], 100)
        self.assertEqual(result["windows"][0]["lag"]["forward"]["catchUpSeconds"], 1.5)
        self.assertNotIn("sample-", canonical(result))
        self.assertEqual(result["productionDecision"], "HOLD")
        self.assertEqual(
            replay_lag({"applied": 0, "source": 12020, "added": 60, "commits": list(range(1, 81))}, 1)[
                "catchUpSeconds"
            ],
            600,
        )

    def test_stop(self):
        for change in (
            lambda r: r.update(peakBytes=1000000),
            lambda r: r.update(freezeUs=22000),
            lambda r: r["samples"][0].update(chargeMicros=999),
            lambda r: r["samples"][0].update(status="UNSAFE"),
            lambda r: r["samples"][0].update(status="TIMEOUT"),
            lambda r: r["samples"][0].update(endUs=25000),
            lambda r: r["samples"][0].update(receipt=None, chargeMicros=None),
            lambda r: r["lag"]["forward"].update(commits=[101, 101, 103, 104]),
            lambda r: r["samples"][0].update(
                status="UNSENT", receipt=None, chargeMicros=None, firstUs=None, sentUs=None, endUs=None
            ),
        ):
            plan, obs = load_examples()
            change(obs["rows"][4])
            result = capacity(plan, obs)
            self.assertFalse(result["passed"])
            self.assertEqual(result["stableScheduledRps"], 4)

    def test_no_bills(self):
        plan, obs = load_examples()
        for window in obs["rows"]:
            window.update(freezeUs=None, peakBytes=None, lag=None)
            for sample in window["samples"]:
                sample.update(receipt=None, chargeMicros=None)
        report = capacity(plan, obs)
        self.assertIsNone(report["billedMicros"])
        self.assertEqual(report["stableScheduledRps"], 0)
        self.assertFalse(report["passed"])

    def test_missing(self):
        for change in (
            lambda rows: rows.pop(),
            lambda rows: rows[0]["samples"].pop(),
            lambda rows: rows[1].update(attempt=1),
            lambda rows: rows[0]["samples"][1].update(sentUs=1),
            lambda rows: rows[1]["samples"][0].update(index=False),
            lambda rows: rows[1]["samples"][0].update(receipt=rows[1]["samples"][1]["receipt"]),
        ):
            plan, obs = load_examples()
            change(obs["rows"])
            with self.assertRaises(ValueError):
                capacity(plan, obs)

    def test_cli(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp) / "fixtures"
            export(folder)
            for kind in ("quality", "capacity"):
                plan, rows = [folder / f"{kind}-{key}.json" for key in ("plan", "rows")]
                command = [sys.executable, "-B", ROOT / "scripts/v9_evaluation.py", kind, plan, rows]
                out = subprocess.run(command, text=True, capture_output=True, check=True)
                self.assertEqual(json.loads(out.stdout)["scope"], "OFFLINE")
                rows.write_text('{"actor":"secret","actor":"secret"}')
                out = subprocess.run(command, text=True, capture_output=True, check=False)
                self.assertEqual(out.returncode, 2)
                self.assertNotIn("secret", out.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--example", type=Path)
    mode.add_argument("--measure", type=Path, help="固定向量计时，未测字段为 null，容量校验预期返回 1")
    args = parser.parse_args()
    if args.example or args.measure:
        export(args.example or args.measure, measure=bool(args.measure))
    else:
        unittest.main()
