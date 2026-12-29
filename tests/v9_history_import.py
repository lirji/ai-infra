"""受控历史导出的跨页、迟到、变更与墓碑用例。"""

import json
import runpy
import sys
import tempfile
import unittest
from datetime import timezone, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from v9_history_import import reconcile
from v9_integration import snapshot
from v9_readiness import digest

helpers = runpy.run_path(str(Path(__file__).with_name("v9_integration.py")))
T = "2026-12-25T00:00:00Z"
LATER = "2026-12-27T00:00:00Z"
NOW = datetime(2026, 12, 29, tzinfo=timezone.utc)


def sample():
    version = {
        "version": 1,
        "actor": "Alice",
        "membership": "M",
        "content": "c" * 64,
        "at": T,
    }
    probes = []
    access = []
    for pos, (name, tenant, allow, revoked) in enumerate(
        [
            ("Alice", "unit", True, False),
            ("Bob", "unit", True, False),
            ("Carol", "unit", False, False),
            ("Carol", "neighbor", False, False),
            ("Dan", "unit", True, False),
            ("Dan", "unit", False, True),
        ],
        1,
    ):
        probe = {
            "subject": name,
            "tenant": tenant,
            "ownerTenant": "unit",
            "document": "a_manual",
            "action": "read",
            "expected": allow,
            "afterRevoke": revoked,
        }
        probes.append(probe)
        access.append(
            {
                "row": 1,
                "position": pos,
                "probe": probe,
                "decision": "ALLOW" if allow else "DENY",
                "observedAt": LATER if revoked else T,
                "version": 1 if allow else None,
                "leaked": False,
            }
        )
    doc = {"tenant": "unit", "localId": "a_manual"}
    return {
        "registry": [
            dict(
                **doc,
                kind="document",
                row=1,
                owner="Alice",
                department="sales",
                versions=[version],
                viewers=[],
                probes=probes,
            )
        ],
        "jobs": [
            dict(
                **doc,
                **version,
                task="t1",
                department="sales",
                registered=True,
                settled=True,
                edit=False,
            )
        ],
        "iam": [
            {
                "tenant": "unit",
                "legacyKey": "unit_sales" if rel == "member" else "unit_a_manual",
                "relation": rel,
                "target": target,
            }
            for rel, target in [
                ("owner", "Alice"),
                ("home_dept", "unit_sales"),
                ("parent_space", "unit_default"),
                ("member", "Bob"),
            ]
        ],
        "organization": [
            {
                "tenant": "unit",
                "subject": name,
                "membership": "M" + name if name != "Alice" else "M",
                "department": "sales" if name != "Dan" else "other",
                "start": T,
                "end": None,
                "active": True,
            }
            for name in ("Alice", "Bob", "Dan")
        ],
        "access": access,
    }


def export(root, rows, expiry=None):
    root.mkdir()
    plan = helpers["baseline"]("test", "ISOLATED", {})
    if expiry:
        plan["approvedUntil"] = expiry
    for name, items in rows.items():
        pages = [
            helpers["put"](
                root,
                {
                    "runId": "test",
                    "source": name,
                    "snapshotRef": name,
                    "through": "ok",
                    "number": i,
                    "rows": batch,
                },
            )
            for i, batch in enumerate([[v] for v in items] or [[]], 1)
        ]
        plan["sources"][name] = {
            "sourceRef": name,
            "snapshotRef": name,
            "asOf": plan["cutoff"],
            "through": "ok",
            "count": len(items),
            "pages": pages,
            "approvedUntil": plan["approvedUntil"],
        }
    raw = json.dumps(plan).encode()
    (root / "manifest.json").write_bytes(raw)
    return plan, digest(raw)


class Import(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "in"
        self.data = sample()

    def check(self):
        plan, pin = export(self.root, self.data)
        return reconcile(plan, snapshot(plan, self.root, NOW), pin)

    def test_verified(self):
        report = self.check()
        self.assertTrue(report["complete"])
        self.assertNotIn("Alice", json.dumps(report))

    def test_cross_page(self):
        self.data["registry"].append(
            dict(
                self.data["registry"][0],
                tenant="unit_a",
                localId="manual",
                row=2,
                probes=[
                    dict(p, ownerTenant="unit_a", document="manual")
                    for p in self.data["registry"][0]["probes"]
                ],
            )
        )
        self.assertEqual(self.check()["counts"]["QUARANTINED"], 2)

    def test_missing_page(self):
        plan, _ = export(self.root, self.data)
        plan["sources"]["access"]["pages"].pop()
        with self.assertRaises(ValueError):
            snapshot(plan, self.root, NOW)

    def test_stale(self):
        self.data["jobs"][0]["membership"] = "old"
        self.assertFalse(self.check()["complete"])

    def test_parent_cycle(self):
        self.data["iam"].append(
            {
                "tenant": "unit",
                "legacyKey": "unit_sales",
                "relation": "parent",
                "target": "unit_sales",
            }
        )
        with self.assertRaises(ValueError):
            self.check()

    def test_overlap(self):
        self.data["organization"].append(self.data["organization"][0])
        with self.assertRaises(ValueError):
            self.check()

    def test_orphan(self):
        self.data["iam"].append(dict(self.data["iam"][0], legacyKey="unit_orphan"))
        self.assertEqual(self.check()["orphans"]["iam"], 1)

    def test_override(self):
        v = dict(
            self.data["registry"][0]["versions"][0],
            actor="Dan",
            membership="MDan",
            version=2,
        )
        self.data["registry"][0]["versions"].append(v)
        self.data["jobs"][0]["registered"] = False
        self.data["jobs"].append(
            dict(
                self.data["jobs"][0],
                **v,
                department="other",
                edit=True,
                task="t2",
                registered=True,
            )
        )
        for a in self.data["access"]:
            if a["version"]:
                a["version"] = 2
        self.assertTrue(self.check()["complete"])

    def test_deleted(self):
        self.data["jobs"][0].update(deletedAt=LATER, registered=False)
        self.data["registry"][0]["deletedAt"] = LATER
        self.assertFalse(self.check()["complete"])

    def test_denial(self):
        self.data["access"][-1]["decision"] = "UNAVAILABLE"
        self.assertFalse(self.check()["complete"])


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--example":
        from datetime import timedelta

        expiry = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        print(export(Path(sys.argv[2]), sample(), expiry)[1])
    else:
        unittest.main()
