"""逐项破坏回执验证联验工具。这里的身份、设备、金额和外部系统均为合成数据。"""

import sys
from unittest import TestCase, main

import engine_trial_cases
import evidence_search_cases
import prompt_experiment_cases
import roundtrip_fixture

sys.path.insert(0, "scripts")
from expansion_review import analyze, digest
from field_trials import AGENT_CASES, CLIENTS, DENIED, VECTORS, VERSIONS


def sdk():
    plan = {"clients": {}, "gateways": {"old": "v1", "new": "v2"}, "vectors": {k: digest(k) for k in VECTORS}}
    data = {"clients": {}}
    for lang in CLIENTS:
        client = plan["clients"][lang] = {
            "commit": "repo-" + lang,
            "old": digest(lang + "1"),
            "new": digest(lang + "2"),
        }
        steps = data["clients"][lang] = []
        for i, (artifact, gateway) in enumerate(VERSIONS):
            rows = {}
            for key in VECTORS:
                ref = f"{lang}-{i}-{key}"
                count = int(key != "REJECTED")
                rows[key] = {
                    "receipt": "receipt-" + ref,
                    "operation": ref,
                    "semanticDigest": digest(key),
                    "posts": count,
                    "inferences": count,
                    "delivered": key in ("CHAT", "STREAM"),
                    "lookup": ref if key in ("INTERRUPTED", "LOST_RESPONSE") else None,
                }
            steps.append(
                {
                    "commit": client["commit"],
                    "artifact": client[artifact],
                    "gateway": plan["gateways"][gateway],
                    "vectors": rows,
                }
            )
    return data, plan


def agent():
    plan = {"rounds": 3, "cases": {}}
    data = {"cases": {}}
    for key in AGENT_CASES:
        denied = key in DENIED
        expected = plan["cases"][key] = {
            "state": "DENIED" if denied else "SUCCEEDED",
            "writes": int(not denied and key != "READ"),
            "nano": 0 if denied else 4,
        }
        data["cases"][key] = [
            dict(
                expected,
                reset="reset-" + ref,
                operation=ref,
                receipt="receipt-" + ref,
                reply=expected["state"],
                extraDispatches=0,
                lookup=ref if key in ("LOST_ACK", "REPLAN_PENDING") else None,
                pending=0,
                observedPending=key in ("LOST_ACK", "REPLAN_PENDING"),
                charges=int(not denied),
            )
            for ref in (key + str(i) for i in range(3))
        ]
    return data, plan


def rollback():
    prompt = prompt_experiment_cases.Prompt()
    prompt.setUp()
    plan = {"templatePlan": prompt.plan, "nodes": ["a", "b"], "approval": "sandbox"}
    data = {"experiment": prompt.data, "nodes": {}}
    before = prompt.plan["parentDigest"]
    selected = prompt.candidate["results"]["NORMAL"]["target"]
    for node in plan["nodes"]:
        events = [
            {"stage": stage, "at": i, "version": before if i else selected, "receipt": node + stage}
            for i, stage in enumerate(("FAILURE", "RESTORED", "REREAD"))
        ]
        data["nodes"][node] = {
            "before": before,
            "candidate": selected,
            "approval": "sandbox",
            "events": events,
            "unapproved": 0,
            "production": 0,
        }
    return data, plan


def shadow():
    plan = {"artifact": digest("model"), "nodes": {}}
    data = {"nodes": {}}
    for node in ("a", "b"):
        plan["nodes"][node] = {"segment/request": digest("question")}
        log = {"route": "strong", "calls": 1, "input": 100, "output": 10, "nano": 200}
        row = {
            "question": digest("question"),
            "off": log,
            "on": log.copy(),
            "offReceipt": node + "0",
            "onReceipt": node + "1",
        }
        data["nodes"][node] = {"artifact": plan["artifact"], "requests": {"segment/request": row}}
    return data, plan


def devices():
    p, runs = engine_trial_cases.sample()
    keys = ["devices", "maxGapUs", "maxSkewUs", "fixedNanoPerHour", "electricityNanoPerKwh", "arrivals"]
    plan = dict({k: p[k] for k in keys}, startUs=0, endUs=p["intervalUs"])
    return {"arrivals": [s["arrival"] for s in runs[0]["samples"]], "points": runs[0]["points"]}, plan


def withdrawal():
    plan = {
        "revision": 2,
        "executor": "build",
        "reviewer": "qa",
        "root": "teacher",
        "derived": [],
        "costs": {
            "baseNano": 4,
            "candidateNano": 1,
            "tasks": 1,
            "initialNano": 11,
            "overheadNano": 0,
            "usefulTasks": 4,
        },
    }
    data = {"revision": 2, "probes": {}}
    parent = plan["root"]
    for kind in ("ARTIFACT", "ADAPTER", "CANDIDATE", "CACHE"):
        ref = digest(kind)
        plan["derived"].append({"id": ref, "kind": kind, "parent": parent})
        data["probes"][ref] = {
            "before": "AVAILABLE",
            "after": "DENIED",
            "cacheHits": 0,
            "resident": 0,
            "receipt": "r-" + kind,
        }
        parent = ref
    return data, plan


def page_rebuild():
    _, _, plan, rows, _ = evidence_search_cases.page_fixture()
    probes = [
        {
            "stage": stage,
            "page": "b",
            "generation": i + 1,
            "authRevision": 2,
            "hits": 0,
            "bytes": 0,
            "cacheHits": 0,
            "neighbor": True,
            "receipt": stage,
        }
        for i, stage in enumerate(("REVOKED", "REBUILT"))
    ]
    return (
        {"trial": {"planDigest": digest(plan), "rows": rows}, "probes": {"0": probes}},
        {"pageTrial": plan, "revoked": ["0"]},
    )


def restore():
    plan, legs, _ = roundtrip_fixture.fixture()
    return legs[0]["proof"], {"outbound": plan["outbound"], "maxCapacityMs": plan["maxCapacityMs"]}


def check(kind, data, plan):
    return analyze(kind, data, {"fieldPlan": plan}, 11)


class Field(TestCase):
    def test_sdk(self):
        data, p = sdk()
        kind = "sdk-upgrade/1"
        self.assertEqual(check(kind, data, p)["observations"], 60)
        row = data["clients"]["python"][3]["vectors"]["LOST_RESPONSE"]
        for key, bad in (
            ("inferences", 2),
            ("posts", 2),
            ("lookup", "another"),
            ("semanticDigest", digest("x")),
            ("delivered", True),
        ):
            old, row[key] = row[key], bad
            self.assertEqual(check(kind, data, p)["decision"], "HOLD")
            row[key] = old
        operation = data["clients"]["python"][0]["vectors"]["LOST_RESPONSE"]["operation"]
        row.update(operation=operation, lookup=operation)
        self.assertRaises(ValueError, check, kind, data, p)
        data, p = sdk()
        data["clients"]["java"].pop()
        self.assertRaises(ValueError, check, kind, data, p)

    def test_agent(self):
        d, p = agent()
        kind = "agent-reset/1"
        self.assertEqual(check(kind, d, p)["resets"], 39)
        cases = d["cases"]
        cases["READ"][0]["writes"] = 1
        cases["REVOKED"][1]["writes"] = 1
        cases["LOST_ACK"][1]["charges"] = 2
        cases["LOST_ACK"][0]["observedPending"] = False
        cases["DUPLICATE"][1]["extraDispatches"] = 1
        cases["REPLAN_PENDING"][2]["lookup"] = None
        self.assertEqual(len(check(kind, d, p)["failed"]), 6)
        cases["READ"][1]["reset"] = cases["READ"][0]["reset"]
        self.assertRaises(ValueError, check, kind, d, p)
        cases["READ"].pop()
        self.assertRaises(ValueError, check, kind, d, p)

    def test_rollback(self):
        data, p = rollback()
        kind = "prompt-rollback/1"
        a, b = data["nodes"].values()
        a["events"][-1]["version"] = a["candidate"]
        b["unapproved"] = 1
        self.assertCountEqual(check(kind, data, p)["failed"], ["a", "b"])
        data["nodes"].pop("a")
        self.assertRaises(ValueError, check, kind, data, p)

    def test_shadow(self):
        for patch in ({"route": "other"}, {"calls": 2}, {"nano": None}, {"output": 11}, {"nano": 201}):
            data, p = shadow()
            data["nodes"]["a"]["requests"]["segment/request"]["on"].update(patch)
            self.assertEqual(check("shadow-pair/1", data, p)["decision"], "HOLD")
        data, p = shadow()
        row = data["nodes"]["a"]["requests"]["segment/request"]
        row["off"]["calls"] = row["on"]["calls"] = 0
        self.assertEqual(check("shadow-pair/1", data, p)["decision"], "HOLD")
        data["nodes"]["a"] = data["nodes"]["b"]
        self.assertRaises(ValueError, check, "shadow-pair/1", data, p)

    def test_devices(self):
        for bad in (
            lambda d: d["points"].pop(1),
            lambda d: d["arrivals"].pop(),
            lambda d: d["points"][0]["devices"]["gpu"].update(driver="other"),
        ):
            data, p = devices()
            bad(data)
            self.assertRaises(ValueError, check, "device-window/1", data, p)

    def test_withdrawal(self):
        data, p = withdrawal()
        kind = "model-withdrawal/1"
        self.assertEqual(check(kind, data, p)["recoveryTasks"], 4)
        p["costs"]["overheadNano"] = 3
        self.assertIsNone(check(kind, data, p)["recoveryTasks"])
        self.assertEqual(check(kind, data, p)["decision"], "HOLD")
        p["costs"]["overheadNano"] = 0
        data["probes"][digest("CACHE")]["cacheHits"] = 1
        data["probes"][digest("ARTIFACT")]["after"] = "AVAILABLE"
        self.assertEqual(len(check(kind, data, p)["failed"]), 2)
        data["probes"].pop(digest("CACHE"))
        self.assertRaises(ValueError, check, kind, data, p)

    def test_page(self):
        d, p = page_rebuild()
        d["probes"]["0"][1]["cacheHits"] = 1
        self.assertEqual(check("page-rebuild/1", d, p)["decision"], "HOLD")
        d["probes"]["0"][0]["authRevision"] = 3
        self.assertRaises(ValueError, check, "page-rebuild/1", d, p)
        d["probes"]["0"][0]["authRevision"] = 2
        d["probes"]["0"][1]["generation"] = 1
        self.assertRaises(ValueError, check, "page-rebuild/1", d, p)

    def test_restore(self):
        d, p = restore()
        p["maxCapacityMs"] -= 1
        self.assertEqual(check("site-restore/1", d, p)["decision"], "HOLD")
        d["network"]["ledger"]["successful"] = 1
        self.assertRaises(ValueError, check, "site-restore/1", d, p)


if __name__ == "__main__":
    main()
