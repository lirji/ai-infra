"""脱敏历史登记与独立观测的失败路径。"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from v9_history import Evidence, Registry, audit


def item(row=1, tenant="unit", local="a_manual"):
    return {
        "row": row,
        "tenant": tenant,
        "kind": "document",
        "localId": local,
        "owner": "Alice",
        "department": "Sales",
    }


class History(unittest.TestCase):
    def setUp(self):
        p = {
            "subject": "Alice",
            "tenant": "unit",
            "ownerTenant": "unit",
            "document": "a_manual",
            "action": "read",
        }
        self.plan = {
            "cutoff": "frozen",
            "rows": [item()],
            "probes": [
                dict(p, expected=True),
                dict(p, afterRevoke=True, expected=False),
                dict(p, expected=False, tenant="neighbor"),
                dict(p, subject="Bob", expected=True),
                dict(p, subject="Carol", expected=False),
            ],
        }
        self.data = {
            "registryDigest": "a" * 64,
            "cutoff": "frozen",
            "rows": [
                {
                    "row": 1,
                    "legacyKey": "unit_a_manual",
                    "taskDepartment": "Sales",
                    "iamDepartment": "Sales",
                    "taskOwner": "Alice",
                    "iamOwner": "Alice",
                    "settled": True,
                }
            ],
            "results": [
                {"position": i + 1, "decision": d}
                for i, d in enumerate(["ALLOW", "DENY", "DENY", "ALLOW", "DENY"])
            ],
        }

    def check(self):
        return audit(
            Registry.model_validate(self.plan),
            Evidence.model_validate(self.data),
            "a" * 64,
        )

    def test_changed_registry(self):
        self.data["registryDigest"] = "b" * 64
        with self.assertRaises(ValueError):
            self.check()

    def test_incomplete_same_tenant(self):
        self.plan["probes"].pop()
        self.data["results"].pop()
        self.assertEqual(self.check()["counts"]["UNRESOLVED"], 1)

    def test_access(self):
        self.assertTrue(self.check()["complete"])
        self.data["results"][1]["decision"] = "UNAVAILABLE"
        self.assertFalse(self.check()["complete"])
        self.data["results"][1]["decision"] = "ALLOW"
        self.assertEqual(self.check()["counts"]["QUARANTINED"], 1)

    def test_collision_across_batches(self):
        self.plan["rows"].extend(item(i, "t", str(i)) for i in range(2, 2002))
        self.plan["rows"].append(item(2002, "unit_a", "manual"))
        result = self.check()
        self.assertEqual(result["exceptions"][0]["rows"], [1, 2002])
        self.assertEqual(sum(result["counts"].values()), 2002)
        self.assertNotIn("Alice", json.dumps(result))

    def test_lossy_and_case(self):
        self.plan["rows"][0]["department"] = "Sales "
        self.assertEqual(self.check()["counts"]["QUARANTINED"], 1)
        self.plan["rows"].append(item(2, "Unit", "A_MANUAL"))
        self.assertEqual(self.check()["counts"]["QUARANTINED"], 2)

    def test_gaps(self):
        self.data["rows"][0]["row"] = 2
        self.assertEqual(self.check()["orphanRows"], [2])
        self.assertEqual(self.check()["counts"]["UNRESOLVED"], 1)
        self.data["rows"].append(self.data["rows"][0])
        with self.assertRaises(ValueError):
            self.check()

    def test_static(self):
        self.plan["probes"].clear()
        self.data["results"].clear()
        self.assertFalse(self.check()["complete"])
        self.data["cutoff"] = "stale"
        with self.assertRaises(ValueError):
            self.check()


if __name__ == "__main__":
    unittest.main()
