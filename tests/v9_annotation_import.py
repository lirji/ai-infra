"""R6.1/R6.2 合成导入、隔离、拒绝与预算测试。--example 新目录 可导出可复核的离线样例。"""

import argparse
import json
import runpy
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from v9_annotation_budget import Reservations
from v9_annotation_import import canonical, compare, digest, freeze


def sample(experiment="SEMANTIC"):
    plan, obs = runpy.run_path(str(ROOT / "tests/v9_evaluation.py"))["examples"]()
    batch = []
    for case in plan["cases"]:
        case.pop("reviewers")
        reviews = [
            {"account": person, "at": 10 + i, "answerDigest": digest(case)}
            for i, person in enumerate(("a", "b"))
        ]
        batch.append(
            {
                "case": case,
                "format": "PDF",
                "mappingRevision": "v1",
                "queryFamily": case["queryRef"],
                "reviews": reviews,
            }
        )
    registry = {
        "schema": "v9-annotations/1",
        "lockedAt": 20,
        "expiresAt": 4102444800,
        "experiment": experiment,
        "configuration": digest("settings"),
        "roster": {"a": "one", "b": "two", "c": "three"},
        "developers": ["dev"],
        "batches": [{"digest": digest(batch), "count": len(batch)}],
        "minimumBlind": 1,
        "minimumRecallPpm": 1000000,
        "maxRegressionPpm": 0,
    }
    plans, runner, _ = freeze(registry, [batch], 30)
    rows = {}
    for key, pair in obs["rows"].items():
        rows[key] = {}
        for side, result in pair.items():
            if experiment == "DOCUMENT":
                result.pop("facts")
                result.pop("citations")
                for hit in result["hits"]:
                    for k in ("shared", "generation", "groups"):
                        hit.pop(k)
            rows[key][side] = {
                "access": "DENY" if result["outcome"] == "DENY" else "ALLOW",
                "decision": key + side,
                "modelRequests": 0,
                "emitted": 0,
                "configuration": registry["configuration"],
                "initialHits": digest(key) if experiment == "EXPANSION" else None,
                "bills": [],
                "result": result,
            }
    return (
        registry,
        batch,
        {
            "runner": digest(runner),
            "manifest": digest(plans[0]),
            "rows": rows,
            "observedAt": 30,
        },
    )


def example(target):
    target.mkdir(mode=0o700)
    for name, obj in zip(("registry", "batch", "observations"), sample()):
        (target / (name + ".json")).write_bytes(canonical(obj).encode())


class Annotation(unittest.TestCase):
    def setUp(self):
        self.registry, self.batch, self.report = sample()
        self.row = self.report["rows"]["case-1"]["candidate"]["result"]

    def frozen(self):
        return freeze(self.registry, [self.batch], 30)

    def assess(self):
        return compare(self.registry, self.frozen(), [self.report])

    def refresh(self):
        self.registry["batches"][0]["digest"] = digest(self.batch)

    def test_import(self):
        plans, runner, _ = self.frozen()
        self.assertEqual(plans[0]["schema"], "v9-quality/1")
        for forbidden in (
            "answer",
            "gold",
            "facts",
            "scope",
            "reviewers",
            "BLIND",
            "document-1",
        ):
            self.assertNotIn(forbidden, canonical(runner))
        result = self.assess()
        self.assertTrue(result["passed"])
        self.assertEqual(result["productionDecision"], "HOLD")
        self.assertNotIn("actor-1", canonical(result))

    def test_conflict(self):
        reviews = self.batch[0]["reviews"]
        reviews[0]["answerDigest"] = digest("other")
        self.refresh()
        with self.assertRaises(ValueError):
            self.frozen()
        reviews.append(dict(reviews[1], account="c", at=13))
        self.refresh()
        self.assertEqual(len(self.frozen()[0][0]["cases"][0]["reviewers"]), 3)
        self.batch[0]["case"]["facts"]["amount"] = digest(9)
        self.refresh()
        with self.assertRaises(ValueError):
            self.frozen()

    def test_alias(self):
        self.registry["roster"]["b"] = "one"
        with self.assertRaises(ValueError):
            self.frozen()
        self.registry["roster"]["b"] = "dev"
        with self.assertRaises(ValueError):
            self.frozen()

    def test_leakage(self):
        item = deepcopy(self.batch[0])
        item["case"].update(
            caseId="dev",
            split="DEV",
            family="other",
            queryRef="other",
            sources=[{"sourceRef": "other", "sourceDigest": digest("other")}],
        )
        item["queryFamily"] = "other"
        for r in item["reviews"]:
            r["answerDigest"] = digest(item["case"])
        self.registry["batches"].append({"digest": digest([item]), "count": 1})
        with self.assertRaises(ValueError):
            freeze(self.registry, [self.batch, [item]], 30)

    def test_document(self):
        reg, batch, report = sample("DOCUMENT")
        frozen = freeze(reg, [batch], 30)
        result = compare(reg, frozen, [report])
        self.assertTrue(result["passed"])
        self.assertTrue(
            all(
                s["coverage"] is None and s["evidenceMrr"] is None
                for s in result["strata"]
            )
        )
        report["rows"]["case-1"]["candidate"]["result"]["hits"].pop()
        self.assertFalse(compare(reg, frozen, [report])["passed"])

    def test_missing_exception(self):
        self.row["citations"].pop(1)
        self.assertFalse(self.assess()["passed"])

    def test_wrong_key(self):
        self.row["hits"][0]["groups"][0][0]["key"].reverse()
        self.assertFalse(self.assess()["passed"])

    def test_missing_side_and_leak(self):
        del self.report["rows"]["case-1"]["active"]
        self.report["rows"]["case-3"]["active"]["modelRequests"] = 1
        report = self.assess()
        self.assertFalse(report["passed"])
        self.assertEqual(report["inputs"], 3)
        self.assertEqual(
            {r[-1] for r in report["issues"]}, {"MISSING", "DISCLOSURE", "MISSING_BILL"}
        )

    def test_access_and_execution(self):
        self.report["rows"]["case-2"]["active"]["access"] = "UNAVAILABLE"
        self.report["rows"]["case-3"]["candidate"]["access"] = "REVOKED"
        self.row["status"] = "OCR_FAILED"
        self.assertEqual(
            {r[-1] for r in self.assess()["issues"]},
            {"ACCESS_UNAVAILABLE", "ACCESS_REVOKED", "OCR_FAILED"},
        )

    def test_alignment(self):
        reg, batch, report = sample("EXPANSION")
        frozen = freeze(reg, [batch], 30)
        self.assertTrue(compare(reg, frozen, [report])["passed"])
        event = report["rows"]["case-1"]["candidate"]
        event["initialHits"] = digest("different")
        self.assertFalse(compare(reg, frozen, [report])["passed"])
        event["configuration"] = digest("changed")
        with self.assertRaises(ValueError):
            compare(reg, frozen, [report])

    def test_bills(self):
        event = self.report["rows"]["case-1"]["candidate"]
        event["modelRequests"] = 1
        self.assertFalse(self.assess()["passed"])
        event["bills"] = [{"receipt": "upstream-1", "micros": 14}]
        self.assertEqual(self.assess()["confirmedMicros"], 14)
        event["bills"] *= 2
        event["modelRequests"] = 2
        with self.assertRaises(ValueError):
            self.assess()

    def test_cli(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "cases"
            example(path)
            cmd = [
                sys.executable,
                "-B",
                str(ROOT / "scripts/v9_annotation_import.py"),
                str(path / "registry.json"),
                str(path / "batch.json"),
                "--pin",
                digest(self.registry),
            ]
            summary = json.loads(
                subprocess.check_output([*cmd, "--freeze", str(path / "frozen")])
            )
            self.assertTrue(summary["passed"])
            self.assertTrue(
                json.loads(
                    subprocess.check_output(
                        [*cmd, "--compare", str(path / "observations.json")]
                    )
                )["passed"]
            )
            cmd[-1] = "0" * 64
            self.assertEqual(
                subprocess.run(
                    [*cmd, "--compare", str(path / "observations.json")],
                    capture_output=True,
                    check=False,
                ).returncode,
                2,
            )


class Budget(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.policy = {
            "run": "synthetic",
            "provider": "fixture",
            "model": "fixed",
            "parameters": digest("params"),
            "prompt": digest("prompt"),
            "priceRevision": "p1",
            "currency": "USD",
            "limitMicros": 20,
            "inputPrice": 1000000,
            "outputPrice": 1000000,
            "maxInput": 10,
            "maxOutput": 10,
            "maxRequests": 3,
            "stopOwner": "owner",
        }
        self.path = Path(folder.name) / "budget"
        self.budget = Reservations(self.path, self.policy)

    def reserve(self, key, model="fixed"):
        return self.budget.reserve(
            key,
            digest(key),
            current_policy=dict(self.policy, model=model),
            allowed=True,
            access_revision="rev",
            expected_revision="rev",
        )

    def test_atomic_reserve(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(self.reserve, ("one", "two"))), 1)
        # 超时无回执，重启后仍然占用上限。
        self.budget = Reservations(self.path, self.policy)
        self.assertFalse(self.reserve("three"))

    def test_revision(self):
        self.assertFalse(self.reserve("one", "other"))
        self.assertFalse(self.reserve("two"))

    def test_settle(self):
        self.assertTrue(self.reserve("one"))
        self.budget.settle("one", "r1", 0)
        self.budget.settle("one", "r1", 0)
        self.assertFalse(self.reserve("one"))
        self.assertTrue(self.reserve("two"))
        with self.assertRaises(ValueError):
            self.budget.settle("two", "r1", 0)
        self.assertFalse(self.reserve("three"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--example", type=Path)
    args = parser.parse_args()
    if args.example:
        example(args.example)
    else:
        unittest.main()
