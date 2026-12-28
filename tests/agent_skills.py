"""用真实 CLI、stdio 协议和独立异常样本验证同一套技能。"""

import asyncio
import json
import subprocess
import sys
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

sys.path.insert(0, str(Path("scripts").resolve()))
from skills.__main__ import TOOLS, execute

CLI = str(Path("scripts/agent-skills").resolve())
ROOT = Path(".agents/skills")


def sample(name):
    return json.loads((ROOT / name / "references/example.json").read_text())


def codes(report):
    return {f["code"] for f in report["findings"]}


def cli(args, raw):
    return subprocess.run([CLI, *args], input=raw, text=True, capture_output=True, timeout=15)


class Contracts(unittest.TestCase):
    def test_examples(self):
        self.assertEqual(len(TOOLS), 11)
        ok = {"rag-evidence-evaluation", "capacity-benchmark", "procurement-match", "ai-task-cost"}
        for name, model in TOOLS.items():
            with self.subTest(name=name):
                schema = model.model_json_schema()
                Draft202012Validator.check_schema(schema)
                Draft202012Validator(schema).validate(sample(name))
                self.assertIn("$" + name, (ROOT / name / "agents/openai.yaml").read_text())
                self.assertIn("name: " + name, (ROOT / name / "SKILL.md").read_text())
                call = cli(["run", name], json.dumps(sample(name)))
                self.assertEqual(call.returncode, 0 if name in ok else 1, call.stdout + call.stderr)
                self.assertEqual(json.loads(call.stdout), execute(name, sample(name)))
                for invalid in ({}, dict(sample(name), SECRET="SECRET")):
                    result = execute(name, invalid)
                    self.assertEqual(result["status"], "invalid")
                    self.assertNotIn("SECRET", str(result))

    def test_protocol(self):
        async def exercise():
            async with stdio_client(StdioServerParameters(command=CLI, args=["serve", *TOOLS])) as streams:
                async with ClientSession(*streams) as session:
                    await session.initialize()
                    self.assertEqual({t.name for t in (await session.list_tools()).tools}, set(TOOLS))
                    for name in TOOLS:
                        result = await session.call_tool(name, sample(name))
                        self.assertFalse(result.isError, name)
                        self.assertEqual(result.structuredContent, execute(name, sample(name)))
                    name = "knowledge-permission-audit"
                    inventory = json.loads((ROOT / name / "references/v1-resources.json").read_text())
                    result = await session.call_tool(name, inventory)
                    self.assertFalse(result.isError)
                    self.assertEqual(result.structuredContent, execute(name, inventory))
                    self.assertNotIn("manual", str(result))
            async with stdio_client(
                StdioServerParameters(command=CLI, args=["serve", "quality-trace"])
            ) as streams:
                async with ClientSession(*streams) as session:
                    await session.initialize()
                    self.assertEqual([t.name for t in (await session.list_tools()).tools], ["quality-trace"])
                    for name in ["quality-trace", "ai-task-cost"]:
                        result = await session.call_tool(name, {"SECRET": "SECRET"})
                        self.assertTrue(result.isError)
                        self.assertNotIn("SECRET", str(result))
                        if name == "ai-task-cost":
                            self.assertEqual(result.structuredContent["error"], "not_enabled")

        asyncio.run(asyncio.wait_for(exercise(), 40))

    def test_bad_json(self):
        for raw in ['{"SECRET":5,"SECRET":3}', "x" * 2097153, "[", '{"cases":NaN}']:
            result = cli(["run", "rag-evidence-evaluation"], raw)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("SECRET", result.stdout + result.stderr)
        self.assertEqual(cli(["serve"], "").returncode, 2)

    def test_evidence(self):
        name = "rag-evidence-evaluation"
        x = sample(name)
        c = x["cases"][0]
        c["hits"][0].update(
            id="H", displayName="SECRET.pdf", category=None, index="0", source="ES", score=0.8
        )
        c["hits"][0]["sourceMetadata"].update(
            source_columns="1,2", breadcrumb="系统 > 退款", source_location="rows=4-6"
        )
        self.assertEqual(execute(name, x)["status"], "pass")
        c["hits"].insert(0, dict(c["hits"][0], version="1"))
        result = execute(name, x)
        self.assertEqual(result["metrics"]["evidenceMRR"], 0.5)
        self.assertEqual(codes(result), {"unsupported_citation"})
        c["hits"][0]["docId"] = "SECRET"
        result = execute(name, x)
        self.assertIn("unauthorized_hit", codes(result))
        self.assertNotIn("SECRET", str(result))
        c["gold"]["location"] = {"SECRET": False}
        self.assertNotIn("SECRET", str(execute(name, x)))

    def test_fidelity(self):
        name = "document-fidelity"
        x = sample(name)
        self.assertEqual(codes(execute(name, x)), {"negation_changed", "number_changed", "cell_changed"})
        x["parsed"] = x["source"].copy()
        self.assertEqual(execute(name, x)["status"], "pass")
        x["source"].append(dict(id="2", kind="code", text="  x"))
        self.assertEqual(codes(execute(name, x)), {"lost_block"})
        x["parsed"].insert(0, dict(x["source"][1], text="x"))
        self.assertEqual(codes(execute(name, x)), {"reordered", "code_changed"})

    def test_chunk_boundaries(self):
        name = "document-fidelity"
        x = json.loads((ROOT / name / "references/chunking.json").read_text())
        report = execute(name, x)
        self.assertEqual(codes(report), {"line_range", "anchor_lost", "split_context"})
        self.assertEqual(report["metrics"]["boundaryPassRate"], 0)
        policy, row, txt = x["boundaries"]
        for c in policy["chunks"]:
            c["parent"] = "P1"
        row["chunks"][1]["text"] = "A001,有效"
        txt["chunks"][0]["lines"] = [1, 31]
        report = execute(name, x)
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["metrics"]["boundaryPassRate"], 1)

    def test_trace(self):
        name = "trace-diagnosis"
        x = sample(name)
        x["spans"].append(dict(x["spans"][1], startUs=20, id="other", error=True))
        result = execute(name, x)
        self.assertEqual(result["metrics"]["topSelf"][-1]["selfUs"], 10)
        self.assertEqual(codes(result), {"span_error", "latency_budget"})
        x["spans"][2]["parent"] = "other"
        self.assertEqual(execute(name, x)["error"], "cycle")
        x["spans"][1]["parent"] = "missing"
        self.assertEqual(execute(name, x)["error"], "orphan_span")

    def test_jaeger(self):
        trace = dict(
            traceID="t",
            spans=[
                dict(
                    spanID="s",
                    traceID="t",
                    startTime=1800000000000000,
                    duration=50,
                    tags=[dict(key="http.status_code", value=500), dict(key="token", value="SECRET")],
                )
            ],
        )
        call = cli(["jaeger", "--budget-us", "60"], json.dumps(dict(data=[trace])))
        self.assertEqual(call.returncode, 1)
        self.assertEqual(codes(json.loads(call.stdout)), {"span_error"})
        self.assertNotIn("SECRET", call.stdout + call.stderr)

    def test_permissions(self):
        name = "knowledge-permission-audit"
        x = sample(name)
        before, after = x["probes"]
        self.assertEqual(codes(execute(name, x)), {"stale_grant"})
        after["observed"] = False
        self.assertEqual(execute(name, x)["metrics"]["verifiedRevocations"], 1)
        before.update(expected=False, observed=False)
        self.assertEqual(codes(execute(name, x)), {"unproven_grant"})
        x["probes"].pop(0)
        self.assertEqual(codes(execute(name, x)), {"missing_baseline"})
        after.update(afterRevoke=False, observed=True, tenant="B")
        self.assertEqual(codes(execute(name, x)), {"cross_tenant"})

    def test_permission_resource_inventory(self):
        name = "knowledge-permission-audit"
        x = json.loads((ROOT / name / "references/v1-resources.json").read_text())
        schema = Draft202012Validator(TOOLS[name].model_json_schema())
        schema.validate(x)
        self.assertFalse(schema.is_valid({}))
        result = cli(["run", name], json.dumps(x))
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertEqual(report["findings"], [
            dict(code="invalid_tenant_prefix", resource=2),
            dict(code="ambiguous_resource", first=1, resource=2),
        ])
        self.assertEqual(report["metrics"]["ambiguousResourceKeys"], 1)
        self.assertEqual(report["metrics"]["probes"], 0)
        self.assertNotIn("manual", result.stdout + result.stderr)
        first, second, space = x["v1Resources"]
        resources = [first, space, dict(first, tenant="Unit"), dict(first, tenant="unit-2")]
        self.assertEqual(execute(name, dict(v1Resources=resources))["status"], "pass")
        split = [dict(first, tenant=tenant, localId=local) for tenant, local in
                 [("a", "b_c_d"), ("a_b", "c_d"), ("a_b_c", "d")]]
        report = execute(name, dict(v1Resources=split))
        self.assertEqual(report["metrics"]["ambiguousResourceKeys"], 1)
        self.assertEqual(report["metrics"]["invalidTenantPrefixes"], 2)
        self.assertEqual(report["findingCount"], 4)
        for rows in [[], [first, first], [dict(first, kind="unknown")], [dict(first, token="SECRET")],
                     [dict(first, localId=" ")], [first] * 2001]:
            err = execute(name, dict(v1Resources=rows))
            self.assertEqual(err["status"], "invalid")
            self.assertNotIn("SECRET", str(err))
        x["v1Resources"] = [dict(first, tenant=" SECRET "), first]
        report = execute(name, x)
        self.assertEqual(codes(report), {"invalid_tenant_prefix"})
        self.assertNotIn("SECRET", str(report))

    def test_permission_identity_boundaries(self):
        name = "knowledge-permission-audit"
        whitespace = ["\u00a0", "\u2007", "\u202f", "\u0085", "\x00", "\x7f", "\x9f", "\u3000", " "]
        ids = [value for char in whitespace for value in (char + "PRIVATE", "PRIVATE" + char)] + ["PR\x00IVATE"]
        rows = [dict(tenant=value, localId="d", kind="document") for value in ids]
        rows += [dict(tenant="unit", localId=value, kind="department") for value in ids]
        rows += [dict(tenant="Unit-2", localId="sales_east", kind="department"),
                 dict(tenant="Unit-2", localId="report_v3", kind="document")]
        result = cli(["run", name], json.dumps(dict(v1Resources=rows)))
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("PRIVATE", result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["metrics"]["invalidTenantPrefixes"], len(ids))
        self.assertEqual(report["metrics"]["invalidDepartmentIds"], len(ids))
        self.assertEqual(report["findingCount"], 2 * len(ids))
        self.assertEqual(codes(report), {"invalid_tenant_prefix", "invalid_department_id"})
        self.assertEqual(report["findings"][-1]["resource"], 2 * len(ids))

    def test_permission_uses_the_same_unicode_policy_as_ingestion(self):
        from skills.engineering import invalid_identity
        from chunking_v9_identity import expected

        outside = set(expected()["left"])
        inside = set(expected()["interior"])
        for code in range(0x10000):
            unit = chr(code)
            unpaired = 0xD800 <= code <= 0xDFFF
            self.assertEqual(invalid_identity(unit + "x"), unpaired or code in outside, code)
            self.assertEqual(invalid_identity("x" + unit), unpaired or code in outside, code)
            self.assertEqual(invalid_identity("x" + unit + "x"), unpaired or code in inside, code)
        self.assertFalse(invalid_identity(chr(0x20000)))
        broken = dict(tenant="unit", kind="department", localId="d\ud800")
        result = cli(["run", "knowledge-permission-audit"], json.dumps(dict(v1Resources=[broken])))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout), dict(status="invalid", error="string_unicode",
                                                         path=["v1Resources", 0, "localId"]))

    def test_permission_resource_coverage_and_limits(self):
        name = "knowledge-permission-audit"
        payload = sample(name)
        payload["probes"][1]["observed"] = False
        row = dict(kind="document", tenant="A", localId="D")
        payload["v1Resources"] = [row]
        report = execute(name, payload)
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["metrics"]["expectedAllows"], 1)
        self.assertEqual(report["metrics"]["expectedDenials"], 1)
        self.assertEqual(report["metrics"]["verifiedRevocations"], 1)
        payload["v1Resources"] = [dict(row, kind="space")]
        self.assertEqual(codes(execute(name, payload)), {"resource_not_in_inventory"})
        payload["v1Resources"] = [dict(row, tenant="bad_prefix", localId=f"d{i}") for i in range(2000)]
        report = execute(name, payload)
        self.assertTrue(report["truncated"])
        self.assertEqual(len(report["findings"]), 100)
        self.assertEqual(report["findingCount"], 2002)
        self.assertNotIn("bad_prefix", str(report))

    def test_capacity(self):
        name = "capacity-benchmark"
        x = sample(name)
        x["rounds"].append(dict(concurrency=2, samplesMs=[18.001, 1], elapsedMs=21, failures=1))
        report = execute(name, x)
        self.assertEqual(codes(report), {"failed_requests", "regression", "p95_exceeded"})
        self.assertIsNone(report["metrics"]["highestPassingPrefix"])
        x["rounds"][1]["samplesMs"] = []
        self.assertIn("insufficient_samples", codes(execute(name, x)))

    def test_policy(self):
        name = "policy-conflict"
        x = sample(name)
        self.assertEqual(execute(name, x)["findings"][0]["end"], "2026-05-01")
        x["rules"][1]["start"] = "2026-05-02"
        self.assertEqual(execute(name, x)["status"], "pass")
        x["rules"][0]["start"] = "2026-02-29"
        self.assertEqual(execute(name, x)["status"], "invalid")

    def test_orders(self):
        name = "procurement-match"
        x = sample(name)
        inv = x["invoices"][0]
        x["invoices"].append(inv.copy())
        inv.update(quantity=4, amount="9.21")
        self.assertEqual(codes(execute(name, x)), {"amount_mismatch", "over_billed", "duplicate_invoice"})
        inv["currency"] = "USD"
        self.assertIn("currency_mismatch", codes(execute(name, x)))
        inv["amount"] = True
        self.assertEqual(execute(name, x)["status"], "invalid")

    def test_bid(self):
        name = "bid-response"
        x = sample(name)
        self.assertEqual(execute(name, x)["metrics"]["mandatoryBlocked"], 1)
        x["responses"].append(dict(x["responses"][0], point="审计"))
        self.assertEqual(execute(name, x)["status"], "pass")
        x["responses"].append(dict(x["responses"][0], verdict="deviation"))
        self.assertEqual(codes(execute(name, x)), {"conflict"})

    def test_quality(self):
        name = "quality-trace"
        x = sample(name)
        x["lots"].extend(
            [dict(id="C", parents=["A"], shipped=False), dict(id="D", parents=["B", "C"], shipped=True)]
        )
        x["defects"][0]["lot"] = "B"
        result = execute(name, x)
        self.assertEqual(result["metrics"]["upstream"], [1, 2])
        self.assertEqual(result["metrics"]["potentiallyAffected"], [2, 4])
        x["lots"][0]["parents"] = ["D"]
        self.assertEqual(execute(name, x)["error"], "cycle")

    def test_gap(self):
        name = "knowledge-gaps"
        x = sample(name)
        x["tickets"].append(dict(x["tickets"][0], id="T2", severity=1, resolved=True))
        report = execute(name, x)
        self.assertEqual(report["metrics"]["backlog"][0]["score"], 23)
        x["tickets"][1]["id"] = "T1"
        self.assertEqual(execute(name, x)["error"], "duplicate_id")

    def test_cost(self):
        name = "ai-task-cost"
        x = sample(name)
        x["tasks"].append(dict(id="T2", solved=False))
        x["charges"].append(dict(x["charges"][0], id="C2", amount="0.007000001", task="T2", retry=True))
        report = execute(name, x)
        self.assertEqual(report["metrics"]["perSolved"], "0.010000001")
        self.assertEqual(codes(report), {"budget_exceeded"})
        x["tasks"][0]["solved"] = False
        self.assertIsNone(execute(name, x)["metrics"]["perSolved"])
        x["charges"][1]["currency"] = "CNY"
        self.assertEqual(execute(name, x)["status"], "invalid")


if __name__ == "__main__":
    unittest.main(verbosity=2)
