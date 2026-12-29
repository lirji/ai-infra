# 开工前的离线对照实验

[实施计划](IMPLEMENTATION.md) · [验收矩阵](ACCEPTANCE.md)

在仓库根目录运行，使用 Python 3.10+ 标准库。最后一组还需要项目 Go 工具链及本地模块缓存。以下脚本只用合成输入、已归档的估算记录与本地测试，不启动常驻服务、不调用真实模型。基线为 `6e7836e`。这里刻意保留旧行为以便定位增量，实施后应把目标行为写入正式测试。

<a id="scope"></a>
## E1 两段事实齐全，但品类不同

对应 [A03](QUALITY.md#a03)。给同版本的两段证据附加用于实验的 `scope` 元数据。第一段只有品类和期限，第二段只给拆封例外，先原样交给 [decide](../../scripts/evidence_pilot.py#L13)，再在检索回调模拟范围筛选。当前判断器会隔离不同范围，另用退款规则登记验证来源。

```sh
python3 -B - <<'PY'
import sys
sys.path.insert(0, "scripts")
from evidence_pilot import decide
query = dict(view="tenant-a:view-7", intent="RETURN_ELIGIBILITY",
             policyVersion="v2", tokenBudget=100, maxCandidates=4,
             missingUserFacts=[], remainingMs=lambda: 100)
first = dict(view=query["view"], policyVersion="v2", allowed=True,
             verified=True, degraded=False, tokens=12,
             group="clothing-limit", scope="clothing",
             facts={"category": "clothing", "deadline": "7 days"})

def trial(scope, version, explicit, filtered):
    facts = {"opened_exception": "opened excluded"}
    if explicit:
        facts["category"] = scope
    second = dict(first, group=scope+"-exception", scope=scope,
                  policyVersion=version, facts=facts)
    rounds = iter([[first], [second]])
    def search(view, missing, limit, budget):
        return [h for h in next(rounds) if not filtered or h["scope"] == "clothing"]
    return decide(query, search, lambda: query["view"])["action"]

for inputs, expected in [
    (("clothing", "v2", False), ("ANSWER", "ANSWER")),
    (("electronics", "v2", False), ("NO_ANSWER", "NO_ANSWER")),
    (("electronics", "v2", True), ("NO_ANSWER", "NO_ANSWER")),
    (("clothing", "v1", False), ("NO_ANSWER", "NO_ANSWER"))
]:
    actual = tuple(trial(*inputs, f) for f in (False, True))
    print(inputs, actual)
    assert actual == expected
PY
```

第二行在 6e7836e 原型返回 ANSWER，现已修正为 NO_ANSWER。这个对照说明缺少范围信息的风险，不能证明线上读取链路已经拼错。正式实现应从受信规则登记反查适用范围，再验证变化日期、例外继承及授权，禁止信任请求传入的 scope。新测试把第二行不应合并写成断言。

<a id="cost"></a>
## E2 相同推理费和解决数，不同人工介入

对应 [A05](CORE.md#a05)。四张工单、每单 6000000 纳美元模拟费用、两张解决。在 B 组给其中一张增加转人工事件，在 C 组再移除一笔费用。未转人工数只是当前代理口径。

```sh
python3 -B - <<'PY'
from decimal import Decimal
from uuid import UUID
import sys
sys.path.insert(0, "scripts")
from task_cost import reconcile

def trial(transfer, missing):
    tasks, links, events, usage = [], [], [], []
    for i in range(4):
        key = dict(tenant="tenant-a", app="support", task="t"+str(i))
        tasks.append(dict(key, created=1, project=1))
        states = ["OPEN"]
        if transfer and i == 1:
            states.append("TRANSFERRED")
        states.append("SOLVED" if i < 2 else "UNSOLVED")
        for v, state in enumerate(states, 1):
            events.append(dict(key, source="orders", id=f"{i}-{v}",
                               evidence="fixture", version=v, at=20+5*v, status=state))
        req = str(UUID(int=i+1))
        links.append(dict(key, request=req, attempt=1))
        usage.append(dict(id=req, project=1, at=22, nanoUsd=6000000,
                          evidence="fixture", basis="simulated"))
    window = dict(schema="task-outcome/1", source="orders", basis="simulated",
                  start=0, end=60, cutoff=99, tasks=tasks, links=links)
    r = reconcile(window, events, usage[:-1] if missing else usage)
    per = (Decimal(r["knownUsd"])/r["aiSolved"]
           if r["decision"] == "REVIEW" and r["aiSolved"] else None)
    print(r["decision"], r["solved"], r["aiSolved"], r["usdPerSolved"], per)
    return r, per

a, pa = trial(False, False)
b, pb = trial(True, False)
c, pc = trial(True, True)
assert a["usdPerSolved"] == b["usdPerSolved"] == "0.012000000"
assert pa == Decimal(".012") and pb == Decimal(".024")
assert c["decision"] == "HOLD" and c["usdPerSolved"] is None and pc is None
PY
```

应依次看到 REVIEW、REVIEW、HOLD。第二组总推理费除以未转人工解决数翻倍。没有独立处理时长、完整介入记录或正式结算，不能据此计算企业 ROI。

<a id="context"></a>
## E3 摘要的成本临界点

对应 [A07](INFERENCE.md#a07)。[历史采样程序](../../tests/server_context.py#L44-L55) 的第 5–8 条费用依次为直接回答、建摘要、首次压缩后回答、复用回答。只读两份已提交记录，勿执行需要真实模型的历史采样程序。

```sh
python3 -B - <<'PY'
from decimal import Decimal
from pathlib import Path
import json
for name, expected in (("server-context", 2), ("server-context-recheck", 10)):
    data = json.loads(Path("docs/results", name+".json").read_text(), parse_float=Decimal)
    assert len(data["usd"]) == 10 and all(data["correct"])
    full, build, first, reuse = data["usd"][4:8]
    n = next(i for i in range(1, 1001) if build + first + (i-1)*reuse < i*full)
    print(name, n, build+first+(n-1)*reuse, n*full)
    assert n == expected
PY
```

[首次记录](../results/server-context.json)假定单价与复用成本不变，第 2 次总计 0.003954 对 0.005164 美元。[复测记录](../results/server-context-recheck.json)第 10 次为 0.008254 对 0.008540 美元。次数含首次回答，后续费用按固定前缀外推。未计前缀变化和重做摘要，不代表真实重复实验或已实现节省。

<a id="sets"></a>
## E4 区分基础问法与组合覆盖

对应 [A06](QUALITY.md#a06)。从 [关联问法](../../tests/business/linked.json)、[客服目录](../../tests/business/catalog.json) 读取输入，对照 [测试组合](../../tests/business/portfolio.py#L123) 复算。运行组合数不能当作独立业务语义数。

```sh
python3 -B - <<'PY'
from pathlib import Path
import json
base = Path("tests/business")
linked = json.loads((base/"linked.json").read_text())
catalog = json.loads((base/"catalog.json").read_text())
q1 = [q for group in linked.values() for q in group]
q2 = [q for row in catalog[:10] for q in row[2:5]]
counts = len(set(q1)), len(q1)*4*10, len(set(q2)), len(q2)*5
print(counts)
assert counts == (100, 4000, 30, 150)
PY
```

100 条不同原始字符串各乘 4 种语境和 10 种查询组合。客服另为 30 条各乘 5 种语境。此处未运行服务或统计真实检索正确率。

## E5 现有接入、回执与候选边界

对应 A01、A03、A05、A10、A12、A14、A15 及图文输入校验。按仓库已有测试核对。最后一项只在临时目录加载影子制品并构造测试请求，不向供应商发推理。

```sh
set -eu
python3 -B tests/task_cost.py
python3 -B tests/evidence_pilot.py
python3 -B tests/tool_receipts.py
python3 -B tests/router_pilot.py
python3 -B tests/iteration_execution.py
python3 -B runtime/test_compare_gpu.py
if [ -x .local/go/bin/go ]; then export PATH="$PWD/.local/go/bin:$PATH"; fi
(cd gateway && GOPROXY=off GOTOOLCHAIN=local go test -count=1 -run '^(TestPinnedGPT|TestPinnedGPTDiscoveryAndWire|TestShadowExclusions)$' -v .)
```

预期所有命令退出 0。显式 GPT 与自动换模组合被拒，影子建议不得覆盖固定型号、流式请求、无价或过期制品。工具 UNKNOWN 状态只能按原操作查询，丢失领域回执不能认定写入成功。硬件比较器测试只验证输入和流式解析，未实际占用 GPU。

<a id="skills"></a>
## E6 首批三个业务技能的手算对照

对应 [A08](APPLICATIONS.md#a08)。本组还需要已有的[本地技能环境](../AGENT_SKILLS.md#首次使用)。三例故意留下待办，CLI 的 review 和退出码 1 均是预期。这里只验证规则，模型提取准确率需另行测试。

```sh
python3 -B - <<'PY'
from pathlib import Path
import json
import subprocess

def review(name, payload):
    result = subprocess.run(
        ["scripts/agent-skills", "run", name],
        input=json.dumps(payload, ensure_ascii=False),
        text=True, capture_output=True, timeout=20)
    assert result.returncode == 1, (name, result.returncode)
    out = json.loads(result.stdout)
    assert out["status"] == "review" and not out["truncated"]
    print(name, [r["code"] for r in out["findings"]])
    return out

item = dict(supplier="S", sku="P1", unit="件")
p = review("procurement-match", dict(
    orders=[dict(item, id="P", quantity=10, unitPrice="8.00", currency="CNY")],
    receipts=[dict(item, id="R", line="P", quantity=6)],
    invoices=[dict(item, id="I", line="P", quantity=7, currency="CNY", amount="56.00")]))
assert p["metrics"]["balances"] == [dict(order=1, openDelivery=4, openInvoice=-1)]
assert {r["code"] for r in p["findings"]} == {"pending_receipt", "over_billed"}

rule = dict(topic="退款", scope="服装")
c = review("policy-conflict", dict(rules=[
    dict(rule, id="a", version="1", start="2026-01-01", end="2026-01-10", decision="7天"),
    dict(rule, id="b", version="2", start="2026-01-10", end="2026-01-15", decision="14天")]))
assert c["findings"] == [dict(code="conflict", rules=[1,2],
                              start="2026-01-10", end="2026-01-10")]

bid = json.loads(Path(".agents/skills/bid-response/references/example.json").read_text())
b = review("bid-response", bid)
assert b["metrics"]["mandatoryBlocked"] == 1
assert b["findings"][0]["code"] == "missing"
PY
```

预期采购有待验收和超开，未交 4 件、超开 1 件，金额与开票数量相符。制度重叠仅 1 月 10 日。投标缺一个强制子项。将采购发票金额改为 55 元时还应新增 amount_mismatch，可作为接入时的反例。
