"""冻结清单与独立观测反例。全为临时文件，审批和归档均为合成记录。"""

import json
import runpy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from v9_integration import MANDATORY, PATHS, isolation, operation, verify
from v9_readiness import date, digest

T = "2026-12-28T00:00:00Z"
NOW = "2026-12-28T01:00:00Z"
END = "2026-12-31T00:00:00Z"


def put(root, data):
    raw = json.dumps(data).encode()
    ref = digest(raw)
    (root / (ref + ".json")).write_bytes(raw)
    return ref


def baseline(run, scope, sources):
    artifacts = {
        "platformCommit": "a" * 40,
        "infraCommit": "b" * 40,
        "authorityCommit": "c" * 40,
        "images": "1" * 64,
        "sdk": "2" * 64,
        "migrations": "3" * 64,
        "model": "4" * 64,
        "schema": "5" * 64,
        "driver": "6" * 64,
    }
    return {
        "schema": "v9-integration-input/1",
        "runId": run,
        "environment": scope,
        "partitionRef": "P",
        "artifacts": artifacts,
        "policyRevision": "v1",
        "cutoff": T,
        "approvedUntil": END,
        "sources": sources,
    }


def receipts(root, revoked=None, effects=1, archive=True):
    q = {
        "opId": "resume",
        "fingerprint": "c" * 64,
        "applicant": "a",
        "reviewer": "b",
        "operator": "c",
        "revision": 1,
        "action": "RESUME_READ",
        "retainUntil": END,
    }
    approval = put(
        root,
        {
            "request": q,
            "outcome": "APPROVED",
            "issued": T,
            "expires": END,
            "revoked": revoked,
        },
    )
    base = {"opId": "resume", "fingerprint": q["fingerprint"]}
    pre = put(root, dict(**base, sequence=1, state="PENDING", at=T, receipt=approval))
    target = put(root, dict(**base, operator="c", at=NOW, effects=effects, revision=1))
    post = put(
        root, dict(**base, sequence=2, state="SUCCEEDED", at=NOW, receipt=target)
    )
    retained = put(
        root,
        {
            "events": [pre, post],
            "writeOnce": archive,
            "denialVerified": True,
            "retainedUntil": END,
            "preArchivedAt": T,
            "postArchivedAt": NOW,
        },
    )
    return q, {
        "approval": approval,
        "pre": pre,
        "target": target,
        "post": post,
        "archive": retained,
    }


class Integration(unittest.TestCase):
    def setUp(self):
        self.g = runpy.run_path(str(Path(__file__).with_name("v9_readiness.py")))[
            "Gate"
        ]()
        self.g.setUp()
        self.addCleanup(self.g.doCleanups)
        self.root = self.g.root

    def setup_bundle(self, omit=False, swap=False, fake=False, bypass=None, drop=False):
        g = self.g
        g.create(tests=1)
        runs = {}
        for check in g.candidate["checks"]:
            run = check["runId"]
            frozen = baseline(
                run, check["scope"], {"source": put(self.root, {"cutoff": T})}
            )
            g.candidate["artifactManifest"] = put(self.root, frozen["artifacts"])
            if swap and check["package"] == "R2":
                frozen["artifacts"]["authorityCommit"] = "d" * 40
            package = check["package"]
            cases = {}
            observations = {}
            for key in MANDATORY.get(package, ("probe",)):
                expected = observed = {"writes": 0}
                if key == "R3.1-02":
                    expected, observed = receipts(self.root)
                if key == "R3.1-01":
                    expected = observed = {
                        "decision": "DENY",
                        "effects": 0,
                        "unlocked": False,
                    }
                if (key == "R1.2-01" and bypass != "R1") or (
                    key == "R3.1-02" and bypass == "R3"
                ):
                    expected, observed = "ISOLATION", self.paths()
                if drop and key == "R2.2-04":
                    continue
                cases[key] = expected
                obs = put(self.root, {"caseId": key, "runId": run, "data": observed})
                observations[key] = {
                    "status": "PASS",
                    "substitute": fake,
                    "observation": obs,
                }
            if omit:
                cases["missing"] = expected
            plan = {
                "baseline": frozen,
                "package": check["package"],
                "scope": check["scope"],
                "cases": cases,
            }
            ref = put(self.root, plan)
            check["inputManifest"] = ref
            runs[run] = put(
                self.root,
                {
                    "inputManifest": ref,
                    "runId": run,
                    "cases": observations,
                    "observedAt": NOW,
                },
            )
            result = json.loads(
                (self.root / (check["evidenceRef"] + ".json")).read_bytes()
            )
            result.update(
                inputManifest=ref,
                tests=len(cases),
                binding={k: v for k, v in g.candidate.items() if k != "checks"},
            )
            check["evidenceRef"] = put(self.root, result)
            g.register["runs"][run]["evidenceRef"] = check["evidenceRef"]
        g.approve()
        return verify(
            g.candidate,
            {
                "schema": "v9-independent/1",
                "registration": g.register,
                "observations": runs,
            },
            self.root,
            g.now,
        )

    def test_complete(self):
        result = self.setup_bundle()
        self.assertTrue(result["eligibleForReview"])
        self.assertEqual(result["productionDecision"], "HOLD")

    def test_missing_from_both(self):
        with self.assertRaises(ValueError):
            self.setup_bundle(drop=True)

    def test_incomplete_cases(self):
        with self.assertRaises(ValueError):
            self.setup_bundle(omit=True)

    def test_swapped_build(self):
        with self.assertRaises(ValueError):
            self.setup_bundle(swap=True)

    def test_substitute(self):
        with self.assertRaises(ValueError):
            self.setup_bundle(fake=True)

    def paths(self):
        return [
            {
                "path": path,
                "control": "ALLOW",
                "decision": "DENY",
                "bytes": 0,
                "writes": 0,
                "fence": 3,
                "previousFence": 2,
            }
            for path in PATHS
        ]

    def test_isolation(self):
        rows = self.paths()
        isolation(rows)
        for changes in (
            {"control": "DENY"},
            {"bytes": 1},
            {"writes": True},
            {"fence": 2},
            {"decision": "UNAVAILABLE"},
        ):
            with self.assertRaises(ValueError):
                isolation([dict(rows[0], **changes), *rows[1:]])

    def test_wrong_evidence(self):
        for package in ("R1", "R3"):
            with self.assertRaises(ValueError):
                self.setup_bundle(bypass=package)

    def test_archive_time(self):
        for observed, now in ((T, NOW), (NOW, END)):
            with self.assertRaises(ValueError):
                operation(*receipts(self.root), self.root, date(observed), date(now))

    def test_revoke_and_archive(self):
        for changes in ({"revoked": T}, {"archive": False}, {"effects": 2}):
            with self.assertRaises(ValueError):
                operation(
                    *receipts(self.root, **changes), self.root, date(NOW), date(NOW)
                )


if __name__ == "__main__":
    unittest.main()
