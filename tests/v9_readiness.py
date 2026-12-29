"""独立复核清单正反例。所有输入为临时合成数据。"""

import json
import sys
import tempfile
import unittest
import zipfile
from datetime import timezone, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from v9_readiness import REQUIRED, components, digest, execution, parse, review


class Gate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now = datetime(2026, 12, 29, tzinfo=timezone.utc)
        self.end = "2026-12-30T00:00:00Z"

    def create(self, **change):
        binding = {
            "schema": "v9-readiness/1",
            "candidate": "c",
            "partitionRef": "P",
            "policyRevision": "v1",
            "platformCommit": "a" * 40,
            "infraCommit": "b" * 40,
            "artifactManifest": "e" * 64,
        }
        checks = []
        runs = {}
        for package, scopes in REQUIRED.items():
            for scope in scopes:
                base = {
                    "package": package,
                    "scope": scope,
                    "runId": package + "-" + scope,
                    "inputManifest": "c" * 64,
                }
                result = dict(
                    **base,
                    binding=binding,
                    tests=4,
                    skipped=0,
                    failures=0,
                    unresolved=0,
                    substitutes=False,
                    status="PASS",
                )
                if package == "R5" and scope == "OFFSITE":
                    result.update(change)
                raw = json.dumps(result).encode()
                ref = digest(raw)
                (self.root / (ref + ".json")).write_bytes(raw)
                checks.append(dict(**base, evidenceRef=ref))
                runs[base["runId"]] = {"evidenceRef": ref, "validUntil": self.end}
        self.candidate = dict(**binding, checks=checks)
        self.register = {"schema": "v9-register/1", "runs": runs, "reviews": []}
        self.approve()

    def approve(self):
        key = digest(
            json.dumps(self.candidate, sort_keys=True, separators=(",", ":")).encode()
        )
        self.register.update(
            candidateDigest=key,
            reviews=[
                {
                    "role": role,
                    "reviewer": "person" + role,
                    "candidateDigest": key,
                    "approved": True,
                    "validUntil": self.end,
                }
                for role in ("business", "permissions", "operations")
            ],
        )

    def gate(self):
        result = review(self.candidate, self.register, self.root, self.now)
        self.assertEqual(result["productionDecision"], "HOLD")
        return result["eligibleForReview"]

    def test_complete_and_missing(self):
        self.create()
        self.assertTrue(self.gate())
        for row in list(self.candidate["checks"]):
            self.candidate["checks"].remove(row)
            self.approve()
            self.assertFalse(self.gate())
            self.candidate["checks"].append(row)

    def test_bad_results(self):
        for field, value in [
            ("substitutes", True),
            ("tests", 0),
            ("skipped", 1),
            ("failures", 1),
            ("unresolved", 1),
            ("status", "UNKNOWN"),
        ]:
            self.create(**{field: value})
            self.assertFalse(self.gate())

    def test_stale_and_replayed(self):
        self.create()
        self.register["reviews"][1]["validUntil"] = "2026-12-29T00:00:00Z"
        self.assertFalse(self.gate())
        self.approve()
        self.register["reviews"][1]["reviewer"] = "personbusiness"
        with self.assertRaises(ValueError):
            self.gate()
        self.candidate["partitionRef"] = "other"
        self.approve()
        with self.assertRaises(ValueError):
            self.gate()

    def test_omitted_and_tampered(self):
        self.create()
        ref = self.candidate["checks"][0]["evidenceRef"]
        path = self.root / (ref + ".json")
        path.unlink()
        self.assertFalse(self.gate())
        path.write_bytes(b"{}")
        with self.assertRaises(ValueError):
            self.gate()
        with self.assertRaises(ValueError):
            parse(b'{"tests":1,"tests":2}')

    def test_execution(self):
        row = {
            "schema": "v9-execution/1",
            "scope": "SYNTHETIC",
            "production": "HOLD",
            "before": "RECEIVED",
            "after": "MANUAL_REVIEW",
            "error": "EXECUTION_DENIED",
            "writes": 0,
            "allowedWrites": 2,
            "allowedState": "READY",
            "legacy": "EXECUTION_REVIEW_REQUIRED",
            "timeout": "EXECUTION_UNAVAILABLE",
        }
        self.assertTrue(execution(row)["verified"])
        for key, bad in (
            ("writes", False),
            ("writes", 1),
            ("after", "READY"),
            ("scope", "TARGET"),
        ):
            with self.assertRaises(ValueError):
                execution(dict(row, **{key: bad}))

    def test_versions(self):
        app = self.root / "app.jar"
        db = self.root / "db.jar"
        for path, libs in (
            (
                app,
                [
                    "client-1.17.0",
                    "protobuf-java-3.25.8",
                    "grpc-core-1.75.0",
                    "mysql-connector-j-9.1.0",
                    "elasticsearch-java-8.13.4",
                ],
            ),
            (
                db,
                [
                    "mysql-connector-j-8.4.0",
                    "flyway-core-11.14.1",
                    "flyway-mysql-11.14.1",
                ],
            ),
        ):
            with zipfile.ZipFile(path, "w") as z:
                for lib in libs:
                    z.writestr("BOOT-INF/lib/" + lib + ".jar", "")
        self.assertEqual(
            components(app, db, "1.19.2")["blocking"], ["QDRANT_VERSION_GAP"]
        )
        self.assertFalse(components(app, db, "1.18.0")["blocking"])
        with zipfile.ZipFile(app, "a") as z:
            z.writestr("BOOT-INF/lib/client-1.18.0.jar", "")
        with self.assertRaises(ValueError):
            components(app, db, "1.18.0")


if __name__ == "__main__":
    unittest.main()
