"""从现有测试生成 18 项联验的脱敏示例和空白记录。只接受全新输出目录。"""

import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import claim_trial_cases
import engine_trial_cases
import evidence_search_cases
import field_trial_cases as field
import incident_trial_cases
import quality_trial_cases
import roundtrip_fixture
import route_audit_cases
import task_capacity_cases
import training_trial_cases
from delivery_audit import inventory
from engine_trial import FACTORS
from expansion_review import canonical, digest, raw_digest, review
from v9_evaluation import require


def experiments():
    """同一混合到达流，六个因素分别保持其余参数不变。每个因素一份独立导出。"""
    values = {"batch": "16", "cache": "off", "precision": "int8", "draft": "small", "split": "yes", "replicas": "2"}
    for factor in FACTORS:
        plan, runs = engine_trial_cases.sample()
        plan.update(factor=factor, candidate=dict(plan["base"], **{factor: values[factor]}))
        for i, run in enumerate(runs):
            run["launch"] = f"{factor}-{i}"
            run["config"] = digest(plan["candidate" if i % 2 else "base"])
        yield "W09.02/" + factor, "engine-trial", {"planDigest": digest(plan), "runs": runs}, {"enginePlan": plan}


def examples(root):
    runs = task_capacity_cases.fixture()
    yield "W03.04", "task-capacity/1", {"runs": runs}, {"capacityPlan": task_capacity_cases.capacity_plan(runs)}
    data, plan, registry = quality_trial_cases.trial()
    yield "W04.06", "quality-trial", data, {"trialPlan": plan, "registry": registry}
    for task, kind, fixture in (
        ("W05.08", "prompt-rollback/1", field.rollback),
        ("W06.02", "sdk-upgrade/1", field.sdk),
        ("W06.07", "agent-reset/1", field.agent),
        ("W08.03", "shadow-pair/1", field.shadow),
        ("W09.01", "device-window/1", field.devices),
        ("W09.08", "model-withdrawal/1", field.withdrawal),
        ("W10.02", "page-rebuild/1", field.page_rebuild),
        ("W10.07", "site-restore/1", field.restore),
    ):
        data, plan = fixture()
        yield task, kind, data, {"fieldPlan": plan}
    data, plan = incident_trial_cases.fixture()
    yield "W07.07", "incident-trial/1", data, {"trial": plan, "custodian": True, "ops": True, "billing": True}
    data, grant = route_audit_cases.sample()
    data["pairs"][0]["risk"] = "CRITICAL"
    yield "W08.02", "route-coverage/2", data, grant
    for shared in (False, True):
        plan, rows = claim_trial_cases.sample(shared=shared)
        name = "common-error" if shared else "comparison"
        yield "W08.05/" + name, "claim-trial", {"planDigest": digest(plan), "rows": rows}, {"verificationPlan": plan}
    yield from experiments()
    data, grant = training_trial_cases.sample(root / "W09.07" / "checkpoint")
    yield "W09.07", "training-trial", data, grant
    _, plan, data = evidence_search_cases.trace_fixture()
    plan["observedGraph"] = True
    for key, row in data["rows"].items():
        row["graph"]["paths"] = list(plan["cases"][key]["gold"])
    yield "W10.04", "trace-trial", data, {"tracePlan": plan}
    plan, legs, faults = roundtrip_fixture.fixture()
    yield (
        "W10.08",
        "site-roundtrip",
        {"planDigest": digest(plan), "legs": legs, "faults": faults},
        {"roundtripPlan": plan},
    )
    # 不预填成功断言、实测值或签批。保管人必须按组细分案例后再冻结。
    tasks, groups = inventory()
    cases = {
        k: {"group": k, "environment": "SYNTHETIC", "binding": "example", "expected": {"待定义": None}}
        for k in sorted(groups)
    }
    plan = {"baseline": digest(tasks), "scope": "example", "revision": "example", "cases": cases, "approvals": {}}
    yield "W11.03", "delivery-audit", {"planDigest": digest(plan), "observations": []}, {"acceptancePlan": plan}


def write(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )


def generate(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    tasks, _ = inventory()
    catalog = {}
    expected_hold = {"W03.04", "W08.02", "W08.05/common-error", "W11.03"}
    for name, kind, data, extra in examples(root):
        folder = root / name
        folder.mkdir(parents=True, exist_ok=True)
        task = name.split("/")[0]
        meta = tasks[task]
        catalog.setdefault(task, []).append(name)
        scope = {"kind": kind, "project": extra.get("project", 7), "purpose": extra.get("purpose", "synthetic")}
        source = folder / "input.example.json"
        write(source, dict(scope, schema="expansion-review/1", data=data))
        grant = dict(
            extra, **scope, schema="review-grant/1", inputDigest=raw_digest(source.read_bytes()), enabled=False
        )
        grant["expires"] = 0
        auth = folder / "grant.example.json"
        write(auth, grant)
        # 连模板自身的摘要也不能激活示例。另用只在历史测试时钟下有效的临时登记走正式入口。
        try:
            review(source, auth, raw_digest(auth.read_bytes()), scope["project"])
        except ValueError:
            pass
        else:
            raise AssertionError(name)
        with NamedTemporaryFile(dir=folder) as tmp:
            test_raw = canonical(dict(grant, enabled=True, expires=20)).encode()
            tmp.write(test_raw)
            tmp.flush()
            result = review(source, Path(tmp.name), raw_digest(test_raw), scope["project"], lambda: 11)
        require(result["releaseAllowed"] is False)
        require(result["decision"] == ("HOLD" if name in expected_hold else "REVIEW"))
        if task == "W11.03":
            require(len(result["result"]["coverageGaps"]) == 296)
            # 独立保管人另行登记每次观测的摘要与到期时间，不从执行记录自动签批。
            observation = {
                key: None
                for key in (
                    "case",
                    "run",
                    "binding",
                    "environment",
                    "executor",
                    "reviewer",
                    "start",
                    "end",
                    "actual",
                    "pending",
                    "blocker",
                )
            }
            write(folder / "observation.template.json", dict(observation, evidence=[]))
        # 登记表保留原任务责任、范围与依赖。示例数据绝不回填为现场观测。
        record = {
            "task": task,
            "caseId": None,
            "items": meta["能力"].split(),
            "dimension": None,
            "owner": meta["主责角色"],
            "prerequisite": meta["外部输入或条件"],
            "criterion": meta["完成判据"],
            "kind": kind,
            "status": "NOT_RUN",
            "environment": None,
            "runId": None,
            "scope": None,
            "commits": {},
            "artifactDigest": None,
            "inputDigest": None,
            "policyRevision": None,
            "authority": None,
            "deletionWatermark": None,
            "start": None,
            "end": None,
            "executor": None,
            "reviewer": None,
            "riskIds": meta["风险与演练"].split(),
            "dependencies": meta["依赖任务"].split(),
            "expected": None,
            "actual": None,
            "pending": None,
            "costBasis": None,
            "exclusions": [],
            "evidenceRefs": [],
            "blocker": None,
            "reason": None,
            "retention": None,
        }
        write(folder / "record.json", record)
    require(len(catalog) == 18 and sum(map(len, catalog.values())) == 24)
    lines = [
        "# 联验采集目录",
        "",
        (
            "全部为合成示例，授权已停用。record.json 是空白记录，现场按案例复制。"
            "真实授权与观察分别由独立保管方和执行方提供。不得把示例当作现场记录或发给模型。"
        ),
        "",
        (
            "各采集表同目录下的 input.example.json 展示观测格式，grant.example.json 展示保管侧登记。"
            " W11.03 另附 [单条观测模板](W11.03/observation.template.json)。"
        ),
        "",
        "| 任务 | 主责 | 外部条件 | 完成判据 | 采集表 |",
        "|---|---|---|---|---|",
    ]
    for task, names in sorted(catalog.items()):
        row = tasks[task]
        links = "、".join(f"[{name.split('/')[-1]}]({name}/record.json)" for name in names)
        lines.append(
            f"| {task} {row['交付内容']} | {row['主责角色']} | {row['外部输入或条件']} | {row['完成判据']} | {links} |"
        )
    (root / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("18 项、24 组示例已复核。现场全部 NOT_RUN，发布保持停用。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    if args.export:
        if args.export.exists():
            parser.error("目标已存在，请选择新目录")
        generate(args.export)
    else:
        with TemporaryDirectory() as tmp:
            generate(Path(tmp) / "kit")
