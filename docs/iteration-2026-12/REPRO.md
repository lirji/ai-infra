# 核查记录与最小复现实验

[迭代报告](REPORT.md) · [实施方案](IMPLEMENTATION.md) · [详细设计](DESIGN.md)

以下结论对应 [e0933a0](https://github.com/lirji/ai-infra/tree/e0933a00ae8cea7491e0a6e9142aa2661dcd9516)。E1 为本机特定时点的只读观察，E2–E4 是合成实验，E5 是仓库检查。命令在项目根目录执行，E2–E4 的 Python 块分别可用 `python3 -B` 运行。升级后保留同一组输入，预期结果按[验收矩阵](DESIGN.md#tests)调整。

<a id="e1"></a>
## E1　本机就绪、授权观察和隔离导出

2026-12-29，台北时间。只读取诊断状态、容器运行状态和已有归档。没有调用恢复、启动、票据写入或生产发布命令。历史目录为本机忽略文件，其他机器须用同版本自有的获准记录。

| 输入 | 观察结果 | 可作出的判断 |
| --- | --- | --- |
| 11:04，`scripts/nexus doctor --recent --deep --json` | 15 个 checks 中 native.pulse、native.ready、docker.vault 为 ok。原生监控/追踪和 Docker 入口等未通过，replicas 查询失败，billing 为 unverified | 当时不能验收双端。缺少采集不能得出生产错误率 |
| `docker ps -a --filter name=nexus-openai` | 备用 web、ingress、control、db 等为 exited | 能解释部分不可达。未查证停机意图或退出根因，不自动拉起 |
| 11:05，[billing_alerts.current](../../scripts/billing_alerts.py)单读当时新鲜的原生本地快照 | 已结束 UTC 日，6 组缺票、7 笔未决、0 组金额差异 | 组数和笔数不能相加。来源可读不能证明预算归属或费用结清 |
| `scripts/nexus observation .local/iam-sdTzTEhz --json` | 旧窗口 31/1441 轮、124 次匹配，第 32 轮 tenancy 超时 1561829 微秒 | 该窗失败。本次未重开授权窗口，不能据此给出当前故障原因 |
| `python3 -B scripts/v9_readiness.py drill .local/v9-drills/5d7c8c1` | ISOLATED，第 6 版，24 份导出、100 条故障映射，productionDecision 为 HOLD | 匹配[第十七批归档](../results/chunking-v9-integration.md)。复算既有归档，不等同在新提交重做演练 |
| `python3 -B scripts/v9_readiness.py execution .local/v9-drills/5d7c8c1-execution.json` | SYNTHETIC，verified 为 true，生产 HOLD | 合成执行凭据有效，未替代真实组织或审批 |

**两组容易混淆的历史数字。** 2026-12-28 [进度](../../CODEX_PROGRESS.md)中“管理追踪、检索与文档分块”记录隔离双代理 6800/6800 成功，500 并发八轮 P95 为 626.74–1015.98 ms。12 月 22 日“RAG 冷缓存和授权长稳”的四组三轮未稳定满足冷 300、热 50 ms。二者对象、负载和日期不同。此次读取的本机巡检文件还留有 12 月 28 日一次 17 ms 的套件 P95，另有双库核对 unavailable。三类数据不能拼成一次成功验收。

<a id="e2"></a>
## E2　渐进退化与单原因覆盖

调用原 [evaluate](../../scripts/business-watch)，仿照[现有单测](../../tests/business_watch.py)替换业务栈、双跑和持久化。目录和状态隔离，题单、MRR、召回、输入量固定。这里只验证 Python 巡检判定，没有产生真实 5050 例响应，也没有经过数据库 LIVE 发布门禁。

| 轮次 | 合成每任务费用 | 套件 P95（ms） | 基线程序结果 |
| --- | ---: | ---: | --- |
| 1 | 1.00 | 100 | SANDBOX |
| 2 | 1.19 | 190 | SANDBOX |
| 3 | 1.41 | 280 | SANDBOX |
| 4 | 1.67 | 410 | SANDBOX |
| 5 | 2.10 | 650 | HOLD，reason 只有 LATENCY_REGRESSION |

第四轮比首轮耗时高 310%，成本高 67%。第五轮费用超过第四轮的 120%，时延也超过 615 ms，后写的时延原因覆盖了费用原因。此结果证明特定输入下的判定行为，未证明真实业务出现过相同退化。

```python
import contextlib, io, json, runpy, sys, tempfile
from pathlib import Path
sys.path.insert(0, "scripts")
evaluate = runpy.run_path("scripts/business-watch")["evaluate"]

def call(*cmd):
    if cmd[-1] == "status":
        return dict(ageHours=1)
    if cmd[-1] == "verify":
        return dict(decision="SANDBOX", operations=dict(usdPerTask=price),
                    quality=dict(mrr=1, recall3=1), contract="fixture",
                    portfolio=dict(linked=4000, customer=150, rag=200, dialog=100,
                                   agent=150, sql=150, workflow=100, security=100, fault=100),
                    p95Ms=ms)
    return dict(decision="SANDBOX", profiles=dict(calls=7), paired={}, agreement=1,
                observations={s: dict(simulatedInputUnits=30) for s in ("oracle", "candidate")})

def record(query):
    if isinstance(query, str):
        return "NEW"
    results.append((query[2], query[3].get("reason")))
    return query[2]

with tempfile.TemporaryDirectory() as d:
    folder = Path(d)
    (folder / "business-stack").mkdir()
    state, catalog = folder / "state", folder / "cat"
    catalog.write_text("[]")
    results = []
    evaluate.__globals__.update(contract=lambda folder: "fixture", LOCAL=folder, STATE=state,
                                CATALOG=catalog, call=call, record=record, statement=lambda *a: a)
    for price, ms in [("1.00", 100), ("1.19", 190), ("1.41", 280), ("1.67", 410), ("2.10", 650)]:
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                evaluate(True, 1)
        except SystemExit as exc:
            assert exc.code == 1
        print(price, ms, results[-1], json.loads(state.read_text())["metrics"]["p95Ms"])
    assert results == [("SANDBOX", None)] * 4 + [("HOLD", "LATENCY_REGRESSION")]
```

<a id="e3"></a>
## E3　临时 Go 网关与接口边界

使用[回环沙箱](../../scripts/sandbox.py)和[进程内占位](../../gateway/sandbox_test.go)。本机已备 Go 模块。该实验不访问真实供应商，不验证跨节点持久幂等。固定模拟输入，分别只改变一个参数。

| 输入 | HTTP 与错误码 |
| --- | --- |
| 128 个 a、42 个研 | 200、200 |
| 43 个研、129 个 a | 400、400，均为 invalid_request |
| 默认部署 max_tokens 为 2048、2049 | 200、400 |
| 同键，依次设置 off、semantic、vector | 200、409 duplicate_request、409 duplicate_request，冲突均返回原请求号 |
| 同键改变 max_tokens | 409 idempotency_conflict |
| 同传两种输出上限 | 400 invalid_request |

```python
import http.client, json, sys
sys.path.insert(0, "scripts")
from sandbox import sandbox

def send(port, extra, headers):
    body = dict(model="nexus-chat", messages=[dict(role="user", content="hello")],
                max_tokens=16, stream=False)
    body.update(extra)
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        conn.request("POST", "/v1/chat/completions", json.dumps(body),
                     {"Content-Type": "application/json", "Authorization": "Bearer test", **headers})
        res = conn.getresponse()
        code = json.loads(res.read()).get("error", {}).get("code")
        if res.status == 409:
            assert res.getheader("X-Original-Request-Id")
        return res.status, code
    finally:
        conn.close()

with sandbox() as (port, _):
    for ch, n, expected in [("a", 128, 200), ("研", 42, 200), ("研", 43, 400), ("a", 129, 400)]:
        actual = send(port, {"user": ch * n}, {})
        print(ch, n, len((ch * n).encode()), actual)
        assert actual == (expected, None if expected == 200 else "invalid_request")
    for n, expected in [(2048, 200), (2049, 400)]:
        assert send(port, {"max_tokens": n}, {})[0] == expected
    idem = {"Idempotency-Key": "sample0001"}
    for mode in ("off", "semantic", "vector"):
        assert send(port, {}, {**idem, "X-Nexus-Cache": mode}) == (
            (200, None) if mode == "off" else (409, "duplicate_request"))
    assert send(port, {"max_tokens": 17}, idem) == (409, "idempotency_conflict")
    assert send(port, {"max_completion_tokens": 16}, {}) == (400, "invalid_request")
```

<a id="e4"></a>
## E4　合成成本排序

使用[技能独立环境](../AGENT_SKILLS.md#首次使用)。每组相同四个任务，每任务一条模拟费用、50 输入和 20 输出 Token。总量均为 280 Token，无重试。0.011 美元是本实验选择的预算，未读取供应商发票。

| 组 | 解决数 | 总额（USD） | 每任务 | 每解决任务 | 技能结果 |
| --- | ---: | ---: | ---: | ---: | --- |
| A | 4 | 0.040 | 0.010 | 0.010 | pass |
| B | 2 | 0.024 | 0.006 | 0.012 | review，budget_exceeded |
| C | 0 | 0.024 | 0.006 | 空 | review，no_resolution |

B 的每任务费用较 A 低 40%，每解决费用高 20%。差异来自解决率假设。该反例仅用于选择统计口径，不能预测模型收益。

```python
import json, subprocess, sys
from decimal import Decimal
sys.path.insert(0, "scripts")
from business_operations import operations

for name, price, n, expected in [("A", "0.010", 4, "0.010000000"),
                                 ("B", "0.006", 2, "0.012000000"),
                                 ("C", "0.006", 0, None)]:
    tasks = [dict(id=f"T{i}", solved=i < n) for i in range(4)]
    charges = [dict(id=f"C{i}", task=f"T{i}", currency="USD", amount=price,
                    inputTokens=50, outputTokens=20, retry=False) for i in range(4)]
    events = [dict(request=c["id"], app="qa", step="answer", run=c["task"],
                   at=i, input=50, output=20) for i, c in enumerate(charges)]
    ledger = [dict(id=c["id"], estimated_usd=Decimal(price), duration=1) for c in charges]
    data = dict(tasks=tasks, charges=charges, currency="USD", budgetPerSolved="0.011")
    p = subprocess.run(["scripts/agent-skills", "run", "ai-task-cost"],
                       input=json.dumps(data), text=True, capture_output=True)
    assert p.returncode == (0 if name == "A" else 1)
    result = json.loads(p.stdout)
    assert result["metrics"]["perSolved"] == expected
    per_task = operations(events, ledger)["usdPerTask"]
    assert Decimal(per_task) == Decimal(price)
    print(name, per_task, expected, result["findings"])
```

<a id="e5"></a>
## E5　仓库门禁和制品边界

基线 [GitHub Actions](https://github.com/lirji/ai-infra/actions/runs/52432085355) 成功。本次在临时目录解出 `git archive e0933a0`，复用本机 Go、独立 PostgreSQL 发行文件和技能环境，复制控制台 node_modules，执行 [scripts/ci](../../scripts/ci) 返回 0。台北时间 11:07:39 至 11:16:37。使用随脚本创建的短期实例和测试页面。模块依赖来自本机已有安装，未验证从空缓存联网安装。

| 检查 | 本次观察 | 限制 |
| --- | --- | --- |
| [策略投递](../../tests/performance.py#L13-L44) | 独立双网关 24 次确认，P95 79.9 ms，最大 89.1 ms | 隔离库短测，不含真实中央身份 |
| [入口](../../tests/edge_capacity.py) | 20 和 50 并发均成功，合计 70/70，P95 分别为 115.79、179.87 ms | 未跑 500 并发正式专项 |
| [业务发布](../../tests/business_release.py) | 旧凭据、重复回执、模板变化等反例及隔离恢复通过 | 测试主动重复写入会触发唯一键错误，预期被捕获。未做异地整套恢复 |
| [控制台](../../tests/console_build.py) | gzip 入口 260126 / 265000 字节，首页健康组件 1530 / 4500 字节，五组浏览器脚本通过 | 入口仅剩 4874 字节，未测真实网络首屏 |
| [监控](../../monitor/rules-test.yml)与[技能](../../tests/agent_skills.py) | promtool 规则通过，技能 20 项，历史核对 7 项，导入 10 项通过 | 静态和隔离测试不代表当前监控已在线或真实历史完整 |

本报告中的 SLO、试点效果线、估算人日与未来接口均未在以上实验中验收。
