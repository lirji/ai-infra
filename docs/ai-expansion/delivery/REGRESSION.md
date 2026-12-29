# 开工前先固定五个反例

[返回实施计划](README.md) · [工单与效益](LEDGER.md) · [评审与评测](QUALITY.md) · [模型登记](MODELS.md)

用下列命令在仓库根目录复核 [41298bc](https://github.com/lirji/ai-infra/tree/41298bcc6e88df39cfd367cab72ca3033a429c52) 的行为。只用仓内合成材料和临时目录。断言描述旧结果，方便判断是否复现。**下方三段只用于旧版本，当前分支不能以旧断言通过为目标。**

当前分支从 ee7a93f 起运行以下正反对照。G1、G2 覆盖末轮送达和工时，G3、G4 覆盖无效票据和样本不足，G5 同时验证未登记引用、有效实物与内容变更。

```bash
python3 -B tests/task_value_cases.py
python3 -B tests/quality_cases.py
python3 -B tests/experiment_cases.py
python3 -B tests/expansion_cli.py
```

<a id="run"></a>
## 1. 三组可执行输入

```bash
python3 -B - <<'PY'
import sys
sys.path[:0] = ["tests", "scripts"]
from task_value_cases import Value

for case in ["fixture", "ordered", "G1-reopen", "G1-late", "G2"]:
    v = Value("test_value")
    v.setUp()
    try:
        outcomes = v.data["outcomes"]
        if case != "fixture":
            v.events[0]["occurredAt"] = 11
            v.data["usage"][0]["at"] = 12
            v.events[-1]["occurredAt"] = 13
        if case == "G1-reopen":
            for n, at, state in [(3, 25, "REOPENED"), (4, 40, "SOLVED")]:
                outcomes.append(dict(outcomes[-1], id=str(n), version=n, at=at, status=state))
        if case == "G1-late":
            v.events[-1]["occurredAt"] = 35
        if case == "G2":
            v.spec["handling"]["rows"] = [
                dict(eventRef=key, taskRef="t42", actorKind="HUMAN", activity="ANSWER",
                     seconds=90, at=8, evidenceRef="staff") for key in ["a", "b"]]
        r = v.check()
        got = r["counts"]["aiOnly"], r["assistedSeconds"], r["roi"]
        print(case, got)
        assert got == ((0, 180, "-82.6") if case == "G2" else (1, 0, "7.4"))
        assert r["decision"] == "REVIEW"
        assert r["counts"]["reopened"] == int(case == "G1-reopen")
    finally:
        v.doCleanups()
PY
```

```bash
python3 -B - <<'PY'
import sys
sys.path.insert(0, "scripts")
from quality_review import draft, paired
p = dict(revision=1, author="owner", body="A {{q}}", variables={"q":10},
         protectedDigest="auth", schemaDigest="schema", maxBytes=20)
a = draft(p, dict(p, body="B {{q}}"), "bob")
print("G3", a["state"])
assert a["state"] == "DRAFT"
base = dict(correct=False, citations=True, leak=False)
rows = [dict(id=str(i), family=str(i), base=base, candidate=dict(base, correct=True),
             risk="CRITICAL", reviewers=["a","b"], nano=3) for i in range(2)]
b = paired(rows, {"dev"}, 6)
print("G4", b)
assert (b["families"], b["interval95"], b["decision"]) == (2, [1, 1], "REVIEW")
PY
```

```bash
python3 -B - <<'PY'
import sys
sys.path.insert(0, "scripts")
from experiment_checks import digest, training
grant = dict(purpose="qa", expires=10, revoked=False, evidence="doc")
row = dict(sample="1", family="dev", source="a", reviewed=True, supported=True)
m = dict(base="b", teacher="t", train=[row], blind=["test"], grants=dict.fromkeys("bta", grant))
p = dict(method="DISTILL", config="cfg", manifest=digest(m), purpose="qa",
         trainingCapNano=11, usefulTasks=4, maxForgettingBps=1)
r = dict(plan=digest(p), data=digest(m), config="cfg", trainingNano=10, validationNano=1,
         baseNano=4, candidateNano=1, criticalErrors=0, forgettingBps=0,
         baselineCorrect=0, candidateCorrect=1)
for key in ("A","B"):
    result = training(p,m,dict(r,checkpoint=key),1)
    print("G5", key, result)
    assert result["decision"] == "REVIEW" and result["trainingAllowed"] is False
PY
```

<a id="target"></a>
## 2. 开发票与通过判据

| 票号、负责方、测试落点 | 隔离变量与目标断言 | 兼容、排查历史与解除条件 |
|---|---|---|
| G1 计量 [task_value_cases](../../../tests/task_value_cases.py) → [A05](LEDGER.md#a05) | 现有正例 OPEN=10、交付=4、SOLVED=20，顺序本身有问题。先改成启动 11、计量 12、交付 13，加独立业务确认与操作关联。再分别测试原始早交付、仅改交付到 35 或增加 25 重开和 40 再结单。三者都不得计独立解决。补 30 新交付且获独立确认，截止 49 未满 10 秒，50 才可判定 | 增加同秒无因果序号、错任务、撤销交付、旧轮人工参与、补迟到事件各一例。[task_export](../../../tests/task_export.py) 保持正序。按定义版本圈出旧快照中有重开或时序疑点的任务，隐藏待核结论，重算追加 |
| G2 财务 [task_value](../../../scripts/task_value.py) → [工时账](LEDGER.md#labor) | 先把 G1 调成合法顺序，单独复测两条 90 秒。原记录只有时长和凭据引用，无法证明是两个人。证据不足应为 `LABOR_UNVERIFIED`、ROI 为空。同人同工作记录重投一次，两个独立人员同时各工作 90 秒可合计 180 秒 | 增加同人跨单重叠 20 秒、重叠有分摊、换班、修订撤销、仅 QA、单价缺失。按来源修订和人时覆盖重算，禁止按相同 evidenceRef 一刀切去重 |
| G3 评审 [quality_cases](../../../tests/quality_cases.py) → [A13](QUALITY.md#a13) | `"bob"`、字典、重复人、本人别名、停用人、服务账号均拒绝成为有效双评。两名不同合格自然人分别提交同一冻结候选的有效票才可送审。草稿与批准分开 | 本地函数先严格验数组，不具备身份服务时仅保存未核草稿。清点旧评审引用，对无独立票据者撤下送审资格。旧代码只返回 DRAFT，未证明发生过发布 |
| G4 评测 [quality_review](../../../scripts/quality_review.py) → [A06](QUALITY.md#a06) | 两族全改善可展示描述值 2/2。推断区间为空，`INCONCLUSIVE / SAMPLE_SHORT`，旧接口映射 HOLD。补 300 条同源改写、缺风险层、相同作者近重复、缺一侧、边界功效不足 | 失效旧小样本的可晋级标记，原始结果保留。用事先冻结的独立样本重跑。足量正例应通过，全错关键题必须阻断，不得靠一律 HOLD 过测 |
| G5 模型治理 [experiment_cases](../../../tests/experiment_cases.py) → [A19](MODELS.md#a19) | 无登记的 A/B 均不可作为已验证检查点。登记 A 的受信清单，A 字节匹配才可复核。仅替换路径指向、一个分片、分词器、适配器、父模型、评测目标或许可任一项均不可晋级 | 旧字符串保留作展示引用，未知或无权的制品隔离。重取完整内容重验并绑定评测与发布。原函数始终 `trainingAllowed=False`，不据此推断训练已实际启动 |

## 3. 如何合并

1. 分三次交付 G1+G2、G3+G4、G5，测试和相应阻断逻辑同次提交。每组保留旧版本失败的输出摘要、新版本正反例、接口序列化和真实 CLI 退出码。涉及的新协议在下游读者升级后才切写。
2. 在 W00 先让旧输入无法出具缺少依据的结论。真实人时、组织票据、样本量和模型登记分别在 W02、W01/W05、W05、W09 接通。阻断缺证和恢复合格路径各需要一次验收。
3. 运行 [expansion_cli](../../../tests/expansion_cli.py) 的过期、换包及越界用例，补执行前撤权、结果输出前撤权、同一输入不同作用域和旧协议报告。字节或结构无效返回 2，有效但证据不足返回 1，可复核返回 0，三种结果均不能授予发布权。将新增用例纳入 [scripts/ci](../../../scripts/ci)。
