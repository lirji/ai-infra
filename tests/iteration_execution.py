"""仅使用合成样本，验证正式输入缺失或矛盾时能否安全拒绝。"""

import json
import runpy
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main

sys.path.insert(0, "scripts")
from task_cost_import import ingest
from v9_annotation_import import freeze
from v9_blind_review import review
from v9_evaluation import EXPECTATIONS, canonical, digest
from v9_offsite_check import verify
from v9_visual_index import PageIndex, matrix


class Execution(TestCase):
    def command(self, *args):
        result = subprocess.run(
            [sys.executable, "-B", *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_compensation(self):
        from uuid import uuid4

        from v9_relation_guard import compensate, fingerprint

        rel = {
            "resource": {"objectType": "document", "objectId": "d"},
            "relation": "owner",
            "subject": {"object": {"objectType": "user", "objectId": "u"}},
        }
        record = {
            "document": "d",
            "revision": uuid4().hex,
            "added": [rel],
            "state": "QUARANTINED",
            "exclusive": True,
            "tenant": "t",
            "executor": "service",
            "opId": str(uuid4()),
            "requestHash": digest("input"),
            "reference": "r",
            "fence": 7,
        }
        request = {
            "opId": str(uuid4()),
            "originalOpId": record["opId"],
            "reference": "r",
            "originalRequestHash": record["requestHash"],
            "expectedGuard": record["revision"],
            "deltaDigest": digest([rel]),
            "fence": 7,
            "approvalRef": "a",
            "auditRef": "b",
            "expiresAt": 30,
        }
        proof = {
            "valid": True,
            "fingerprint": fingerprint("service", "t", request),
            "expiresAt": 30,
        }

        def prepare(now=20):
            return compensate(
                "service",
                "t",
                request,
                record,
                dict(proof, actor="alice", reference="a"),
                dict(proof, actor="bob", reference="b"),
                now,
            )

        body, rev = prepare()
        self.assertNotEqual(rev, record["revision"])
        self.assertEqual(len(body["optionalPreconditions"]), 2)
        self.assertRaises(ValueError, prepare, 30)
        for row, key, value in (
            (record, "exclusive", False),
            (record, "revision", uuid4().hex),
            (record, "added", []),
            (request, "fence", 8),
            (proof, "valid", False),
            (proof, "fingerprint", digest("other")),
        ):
            old = row[key]
            row[key] = value
            self.assertRaises(ValueError, prepare)
            row[key] = old

    def test_blind(self):
        sample = runpy.run_path("tests/v9_annotation_import.py")["sample"]
        for mode in ("DOCUMENT", "SEMANTIC", "EXPANSION"):
            r, b, o = sample(mode)
            policy = {
                "schema": "blind-policy/1",
                "configurationInputDigest": r["configuration"],
                "comparison": mode,
                "quotas": [
                    {
                        "format": "PDF",
                        "risk": "CRITICAL",
                        "expectation": k,
                        "minCount": 1,
                    }
                    for k in sorted(EXPECTATIONS)
                ],
                "minByExpectation": dict.fromkeys(EXPECTATIONS, 1),
                "forbiddenFamilies": [],
                "seed": 7,
                "currency": "USD",
                "priceRevision": "v1",
                "maxCalls": 0,
                "maxMicros": 0,
                "stopOwner": "x",
                "acceptedBy": "y",
                "expiresAt": r["expiresAt"],
            }

            def run(r=r, b=b, o=o, policy=policy):
                r["configuration"] = digest(
                    [policy["configurationInputDigest"], digest(policy)]
                )
                plans, runner, _ = freeze(r, [b], 30)
                o.update(runner=digest(runner), manifest=digest(plans[0]))
                for pair in o["rows"].values():
                    for e in pair.values():
                        e["configuration"] = r["configuration"]
                return review(policy, r, [b], [o], 31)

            self.assertEqual(run()["families"], 1)
            with TemporaryDirectory() as tmp:
                root = Path(tmp)
                for name, data in (
                    ("policy", policy),
                    ("registry", r),
                    ("batch", b),
                    ("obs", o),
                ):
                    (root / name).write_text(canonical(data))
                args = [
                    "scripts/v9_blind_review.py",
                    root / "policy",
                    root / "registry",
                    root / "batch",
                    "--pin",
                    digest(r),
                ]
                self.command(*args, "--freeze", root / "runner")
                for case in json.loads((root / "runner").read_text())["cases"]:
                    self.assertFalse(
                        {"expectation", "reviewers", "facts", "scope"} & case.keys()
                    )
                self.assertTrue(
                    self.command(*args, "--compare", root / "obs")["passed"]
                )
            policy["minByExpectation"]["DENY"] = 2
            self.assertRaises(ValueError, run)
            policy["minByExpectation"]["DENY"] = 1
            policy["forbiddenFamilies"] = [b[0]["case"]["family"]]
            self.assertRaises(ValueError, run)

    def offsite_fixture(self):
        r = runpy.run_path("tests/recovery_watermark.py")
        row = dict(r["row"], fullCapacityAt=1200)
        stores = row["stores"]
        readback = {k: [{"key": "a", "digest": digest(k)}] for k in stores}
        row["stores"] = {
            k: dict(v, digest=digest(readback[k]), expectedDigest=digest(readback[k]))
            for k, v in stores.items()
        }
        common = {
            "runId": "r1",
            "sourceDomain": "a",
            "targetDomain": "b",
            "partition": "p",
            "checkpointRef": "p9",
            "revocationThrough": 10,
            "tombstoneThrough": 10,
        }
        plan = dict(
            common,
            schema="offsite-index/1",
            recovery=r["plan"],
            targetRate=10,
            sustainSeconds=2,
            maxAgeMs=10,
            commits=[
                {
                    "sequence": i,
                    "committedAt": min(95, 10 * i),
                    "stores": [
                        {
                            "name": k,
                            "nativePosition": str(i),
                            "artifactRef": k + str(i),
                            "count": 1,
                            "digest": digest(readback[k]),
                        }
                        for k in stores
                    ],
                }
                for i in range(1, 11)
            ],
        )
        proof = dict(
            common,
            manifest=digest(plan),
            observation=row,
            readback=readback,
            network={
                k: {
                    "oldId": "a" + k,
                    "newId": "b" + k,
                    "attempts": 1,
                    "blocked": 1,
                    "successful": 0,
                }
                for k in stores
            },
            claims=[
                {"instance": "x", "result": "GRANTED"},
                {"instance": "y", "result": "DENIED"},
            ],
            probes={
                k: {
                    "instance": "x",
                    "at": 200,
                    "outcome": "OK"
                    if k in ("current", "restart", "replay")
                    else "DENY",
                    "writes": 0,
                    "receipt": k,
                }
                for k in [
                    "current",
                    "revoked",
                    "deleted",
                    "neighbor",
                    "oldWriter",
                    "restart",
                    "replay",
                ]
            },
            load=[
                {"at": t, "succeeded": 10, "errors": 0, "backlog": 0}
                for t in (200, 1200)
            ],
        )
        return plan,proof

    def test_offsite(self):
        plan,proof=self.offsite_fixture()
        readback=proof["readback"]
        self.assertTrue(verify(plan, proof)["passed"])
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "plan").write_text(canonical(plan))
            (root / "proof").write_text(canonical(proof))
            report = self.command(
                "scripts/v9_offsite_check.py",
                root / "plan",
                root / "proof",
                "--plan-pin",
                digest(plan),
                "--proof-pin",
                digest(proof),
            )
            self.assertEqual(report["productionDecision"], "HOLD")
        for item, key, val in [
            (proof, "revocationThrough", 9),
            (readback, "ledger", []),
            (proof["claims"][1], "result", "GRANTED"),
            (proof["network"]["iam"], "successful", 1),
            (proof["load"][1], "errors", 1),
            (proof["probes"]["deleted"], "outcome", "OK"),
        ]:
            old = item[key]
            item[key] = val
            self.assertRaises(ValueError, verify, plan, proof)
            item[key] = old

    def test_cost(self):
        r = runpy.run_path("tests/task_cost.py")
        w = dict(
            r["window"], basis="confirmed", tasks=r["tasks"][:1], links=r["links"][:1]
        )
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            manifest = directory / "manifest.json"
            m = {
                "schema": "task-sources/1",
                "start": 0,
                "end": w["end"],
                "cutoff": w["cutoff"],
                "mappingRevision": "m1",
                "policyRevision": "p1",
                "source": "orders",
                "tenant": "0",
                "app": "support",
                "project": 1,
                "previous": None,
                "exports": {},
            }

            def load(bills):
                from hashlib import sha256

                for role, parts in {
                    "orders": {"TASKS": w["tasks"], "OUTCOMES": r["events"][:2]},
                    "gateway": {"LINKS": w["links"]},
                    "settlement": {"USAGE": bills},
                }.items():
                    folder = directory / role / "1"
                    folder.mkdir(parents=True, exist_ok=True)
                    files = []
                    for kind, rows in parts.items():
                        raw = "".join(canonical(row) + "\n" for row in rows).encode()
                        (folder / (kind + ".jsonl")).write_bytes(raw)
                        files.append(
                            {
                                "kind": kind,
                                "rows": len(rows),
                                "sha256": sha256(raw).hexdigest(),
                            }
                        )
                    n = sum(i["rows"] for i in files)
                    header = {
                        "schema": "task-import/1",
                        "source": role,
                        "scope": {
                            "tenant": "0",
                            "app": "support",
                            "project": 1,
                            "role": role,
                        },
                        "sequence": 1,
                        "batchId": "b1",
                        "previousDigest": None,
                        "fromExclusive": 0,
                        "throughInclusive": n,
                        "exportedAt": w["cutoff"],
                        "start": 0,
                        "end": w["end"],
                        "cutoff": w["cutoff"],
                        "mappingRevision": "m1",
                        "policyRevision": "p1",
                        "basis": "confirmed",
                        "currency": "USD",
                        "files": files,
                        "evidenceRef": "fixture",
                    }
                    (folder / "manifest.json").write_text(canonical(header))
                    m["exports"][role] = {
                        "source": role,
                        "pages": 1,
                        "sha256": digest(header),
                        "count": n,
                        "through": n,
                    }
                manifest.write_text(canonical(m))
                return ingest(manifest, digest(m), directory, 1)

            pending = load([])
            self.assertEqual(pending["decision"], "HOLD")
            bills = [dict(r["bills"][0], basis="confirmed")]
            self.assertRaises(ValueError, load, bills)
            m["previous"] = pending["version"]
            self.assertEqual(load(bills)["decision"], "REVIEW")
            report = self.command(
                "scripts/task_cost_import.py",
                manifest,
                directory,
                "--pin",
                digest(m),
                "--project",
                "1",
            )
            self.assertEqual(report["decision"], "REVIEW")
            load(bills)
            self.assertEqual(len(list(directory.glob("*/*.json"))), 2)
            self.assertRaises(ValueError, ingest, manifest, digest(m), directory, 2)
            m["policyRevision"] = "p2"
            self.assertRaises(ValueError, load, bills)
            m["policyRevision"] = "p1"
            load(bills)
            m["exports"]["gateway"]["through"] += 1
            manifest.write_text(canonical(m))
            self.assertRaises(ValueError, ingest, manifest, digest(m), directory, 1)
            load(bills)
            (directory / "settlement/1/USAGE.jsonl").write_text("[]")
            self.assertRaises(ValueError, ingest, manifest, digest(m), directory, 1)

    def test_visual(self):
        for invalid in ([[0, 0]], [[1]], [[1, True]], [[1, float("nan")]]):
            self.assertRaises(ValueError, matrix, invalid, 2)
        index = PageIndex("http://127.0.0.1:1", "p", "g", "s", 2)
        self.assertEqual(index.search([[1, 1]], list), [])
        self.assertRaises(
            ValueError, index.search, [[1, 1]], lambda: [{"partition": "q"}]
        )


if __name__ == "__main__":
    main()
