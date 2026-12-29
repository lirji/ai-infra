# 核查记录与最小复现实验

[迭代报告](REPORT.md) · [实施方案](IMPLEMENTATION.md) · [详细设计](DESIGN.md)

续批从 [E6 离线复算](#next-checks)、[E7 权限重授](#iam-check)、[E8 页向量过滤](#vision-check) 开始。E1–E5 对应 [e0933a0](https://github.com/lirji/ai-infra/tree/e0933a00ae8cea7491e0a6e9142aa2661dcd9516)。E1 为本机特定时点的只读观察，E2–E4 是合成实验，E5 是仓库检查。命令在项目根目录执行，E2–E4 的 Python 块分别可用 `python3 -B` 运行。升级后保留同一组输入，预期结果按[验收矩阵](DESIGN.md#tests)调整。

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

<a id="next-checks"></a>
## E6　续批开工前的检查

对应 [7bfa1fa 上的六项实施顺序](IMPLEMENTATION.md#next)。以下命令在仓库根目录运行。E6 的合成检查、E7 和 E8 已在该代码基线验证。正式压测、组织授权、企业盲测和异地切换另验。新增接口及迁移需按各专项反例补测试，现有检查不证明后续实现已完成。

```sh
(
set -e
python3 -B tests/v9_integration.py
python3 -B tests/edge_metrics_test.py
python3 -B tests/task_cost.py
python3 -B tests/v9_annotation_import.py
python3 -B tests/evidence_pilot.py
python3 -B tests/recovery_watermark.py
)
```

### 端到端复算的最小反例

以下用临时目录调用现有命令。合成盲测中可从样例本地计算 pin，真实登记必须从独立保管方取得。正常导入返回 0，条件未达返回 1，盲测或恢复文件无效返回 2。任务核算只区分 0 和 1。每次运行生成的新 UUID 可能改变报告摘要。

```sh
python3 -B - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
from decimal import Decimal
import json, runpy, subprocess, sys
sys.path.insert(0, "tests")
from edge_capacity import check_latency

check_latency([1500.0]*475+[2000.0]*25, 1)
for samples in ([1.]*499, [1.]*474+[1500.001]*26):
    try:
        check_latency(samples, 2)
    except AssertionError:
        continue
    raise AssertionError("轮次缺样或超时未检出")

def cli(*args, code=0):
    p = subprocess.run([sys.executable,"-B",*args], text=True, capture_output=True)
    assert p.returncode == code, (p.returncode, p.stderr)
    return json.loads(p.stdout)

with TemporaryDirectory() as root:
    d = Path(root)
    def save(name, value):
        path = d / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return path
    t = runpy.run_path("tests/task_cost.py")
    cost = ["scripts/task_cost.py",save("w",t["window"]),save("e",t["events"])]
    result = cli(*cost,save("b",t["bills"]))
    assert result["decision"]=="REVIEW" and result["basis"]=="simulated"
    assert Decimal(result["usdPerSolved"])==Decimal(".012")
    assert cli(*cost,save("late",t["bills"][:-1]),code=1)["usdPerSolved"] is None

    sample = d / "sample"
    subprocess.run([sys.executable,"-B","tests/v9_annotation_import.py",
                    "--example",sample],check=True)
    reg = sample/"registry.json"
    pin = sha256(reg.read_bytes()).hexdigest()
    cmd = ["scripts/v9_annotation_import.py",reg,sample/"batch.json","--pin",pin]
    assert cli(*cmd,"--freeze",d/"frozen")["passed"]
    runner = json.loads((d/"frozen"/"runner.json").read_bytes())
    assert all(not {"gold","facts","expectation","reviewers"} & set(c)
               for c in runner["cases"])
    obs = sample/"observations.json"
    assert cli(*cmd,"--compare",obs)["passed"]
    data = json.loads(obs.read_bytes())
    del data["rows"]["case-1"]["candidate"]
    missing = cli(*cmd,"--compare",save("missing",data),code=1)
    assert not missing["passed"] and missing["strata"]==[]

    r = runpy.run_path("tests/recovery_watermark.py")
    recovery = ["scripts/v9_evaluation.py","recovery",save("plan",r["plan"])]
    data = dict(manifest=r["digest"](r["plan"]),rows=[r["row"]])
    ok = cli(*recovery,save("row",data))
    assert ok["passed"] and ok["rtoMs"]==100 and ok["productionDecision"]=="HOLD"
    data["rows"][0]["firstValidAt"]+=1
    assert not cli(*recovery,save("late-row",data),code=1)["passed"]
print("PASS edge boundary, task cost, blind pair, recovery deadline")
PY
```

已复验第 475 个样本恰好 1500 ms 通过，缺一次或第 475 个为 1500.001 ms 时被拒。四个合成任务每解决 0.012 USD，少一笔费用返回空。三题盲测导入后抽去一侧，脚本不再给分层成绩。13 类存储样例 RTO 为 100 ms，晚 1 ms 未通过。这些数值仅用于测试边界。

<a id="edge-checks"></a>
### 另行执行的隔离专项

[组织联调](../results/chunking-v9-integration.md#2026-12-29-条件核销复验)使用对应两仓的已提交对象，保留向量写后和授权写后两条命令。[双代理压测](../OPERATIONS.md#按请求区分登录和授权耗时)需要本机已备妥 `postgres:16-alpine`、`nexus-local/java:current`、`nexus-local/jobs:current` 和 `nexus-local/state-proxy:16`。独占窗口先记录镜像标识、JAR 摘要和拓扑。下面给出现有参数，诊断和验收分开启动，不混用样本。

```sh
mvn -q package
python3 -B tests/identity_queue.py
python3 -B tests/edge_capacity.py --proxy --burst --diagnose --rounds 3
```

完成诊断并锁定制品，在独立窗口执行 `python3 -B tests/edge_capacity.py --check-slo --skill-samples`。保留进程退出码和 `skill-samples` 原文，失败轮也要保存。若测试在导出之前中断，整组缺证。此次文档续订没有重新执行 500 并发专项。

<a id="iam-check"></a>
## E7　验证相同关系重授后的条件删除

[I01](../chunking-v9/ACCEPTANCE_DESIGN.md#iam-next) 的最小存储反例。E7、E8 只用本机已有镜像，容器不映射宿主端口、不挂载目录、不联网。用 Bash 或 Zsh 分别运行完整代码块，临时实例退出后自动移除。E7 用独立内存 schema 模拟新的保护关系。不要在启用命令回显的环境下处理服务凭据。

```sh
(
set -eu
set +x
export SPICEDB_GRPC_PRESHARED_KEY="$(python3 -c 'import secrets;print(secrets.token_hex(24))')"
cid=$(docker run -d --rm --network none --pull=never --log-driver=none \
  -e SPICEDB_GRPC_PRESHARED_KEY authzed/spicedb:v1.56.2 serve \
  --datastore-engine memory --http-enabled --http-addr=:8443 --telemetry-endpoint=)
trap 'docker stop "$cid" >/dev/null' EXIT
docker run --rm -i --pull=never --log-driver=none --network "container:$cid" \
  -e SPICEDB_GRPC_PRESHARED_KEY --entrypoint python3 nexus-local/jobs:current -B - <<'PY'
import json, os, time
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, ProxyHandler
client = build_opener(ProxyHandler({}))
def post(path, **data):
    headers = {"Authorization":"Bearer "+os.environ["SPICEDB_GRPC_PRESHARED_KEY"],
               "Content-Type":"application/json"}
    req = Request("http://127.0.0.1:8443/v1/"+path, json.dumps(data).encode(), headers)
    with client.open(req, timeout=5) as r:
        return json.load(r)
schema = """definition user {}
definition document {
  relation viewer: user
  permission view = viewer
}
definition knowledge_revision {}
definition knowledge_guard {
  relation current: knowledge_revision
}"""
for _ in range(60):
    try:
        post("schema/write", schema=schema)
        break
    except HTTPError:
        raise
    except URLError:
        time.sleep(.25)
else:
    raise RuntimeError("SpiceDB 未就绪")

def rel(kind, name, subject, who):
    return dict(resource=dict(objectType=kind,objectId="unit_doc"),
                relation=name,subject=dict(object=dict(objectType=subject,objectId=who)))
viewer = rel("document","viewer","user","alice")
def guard(g):
    return rel("knowledge_guard","current","knowledge_revision",g)
def swap(old, new, action):
    check = dict(resourceType="knowledge_guard",optionalResourceId="unit_doc")
    ops = [("CREATE",guard(new)),(action,viewer)]
    if old:
        check.update(optionalRelation="current",optionalSubjectFilter={
            "subjectType":"knowledge_revision","optionalSubjectId":old})
        ops.insert(0,("DELETE",guard(old)))
    condition = "OPERATION_MUST_MATCH" if old else "OPERATION_MUST_NOT_MATCH"
    return post("relationships/write",
        optionalPreconditions=[dict(operation=condition,filter=check)],
        updates=[dict(operation="OPERATION_"+op,relationship=r) for op,r in ops])
def allowed():
    return post("permissions/check",resource=viewer["resource"],subject=viewer["subject"],
                permission="view",consistency={"fullyConsistent":True})["permissionship"]

swap(None,"r1","CREATE")
swap("r1","r2","DELETE")
assert allowed() == "PERMISSIONSHIP_NO_PERMISSION"
swap("r2","r3","CREATE")
try:
    swap("r1","r4","DELETE")
except HTTPError as e:
    assert json.load(e)["code"] == 9
else:
    raise AssertionError("旧修订误删")
assert allowed() == "PERMISSIONSHIP_HAS_PERMISSION"
swap("r3","r5","DELETE")
assert allowed() == "PERMISSIONSHIP_NO_PERMISSION"
print("PASS stale revision refused, regrant preserved, current revision accepted")
PY
)
```

结果为 `PASS stale revision refused, regrant preserved, current revision accepted`。先授权 r1，再撤销 r2 并以相同元组重授 r3。持 r1 的旧核销请求收到前置条件失败，当前读权仍在，只有持 r3 的新请求能撤销。该实验只验证存储事务。真实组织、审批、写者独占和跨库接管仍需 I01-1 至 I01-4。

<a id="vision-check"></a>
## E8　验证多向量排序、白名单与删除

[I12](DESIGN.md#vision-next) 的二维矩阵只测试查询契约。第 3 点属于另一分区，第 4 点与正确页同分但不在允许集合。重复写同 ID 后返回第 1、2 点，得分为 2、1。收紧允许集合后只返回第 2 点。删除第 1 点再按旧集合查询也只能看到第 2 点。

```sh
(
set -eu
cid=$(docker run -d --rm --pull=never --network none --log-driver=none \
  -e QDRANT__TELEMETRY_DISABLED=true qdrant/qdrant:v1.19.2)
trap 'docker stop "$cid" >/dev/null' EXIT
docker run --rm -i --pull=never --log-driver=none --network "container:$cid" \
  --entrypoint python3 nexus-local/jobs:current -B - <<'PY'
import json, time
from urllib.request import Request, build_opener, ProxyHandler
client = build_opener(ProxyHandler({}))
def call(method, path, data=None):
    url = "http://127.0.0.1:6333" + path
    body = None if data is None else json.dumps(data).encode()
    req = Request(url, body, {"Content-Type":"application/json"}, method=method)
    with client.open(req, timeout=5) as r:
        return json.load(r)

for _ in range(60):
    try:
        info = call("GET", "/")
        break
    except OSError:
        time.sleep(.25)
else:
    raise RuntimeError("Qdrant 未就绪")
assert info["version"] == "1.19.2"
base = "/collections/page_demo"
call("PUT", base, {"vectors":{"size":2,"distance":"Dot",
    "multivector_config":{"comparator":"max_sim"}},"hnsw_config":{"m":0}})
q = [[1.,0.],[0.,1.]]
points = [{"id":i, "vector":q if i!=2 else [q[0],q[0]],
           "payload":{"partition":"other" if i==3 else "p","space":"s"}}
          for i in (1,2,3,4)]
for _ in range(2):
    call("PUT", base+"/points?wait=true", {"points":points})
def search(ids):
    must = [{"key":"partition","match":{"value":"p"}},
            {"key":"space","match":{"value":"s"}}, {"has_id":ids}]
    res = call("POST", base+"/points/query",
               {"query":q,"filter":{"must":must},"params":{"exact":True},"limit":5})
    return [(p["id"],p["score"]) for p in res["result"]["points"]]

assert search([1,2,3]) == [(1,2.),(2,1.)]
assert search([2]) == [(2,1.)]
call("POST", base+"/points/delete?wait=true", {"points":[1]})
assert search([1,2,3]) == [(2,1.)]
print("PASS", info["version"], "MaxSim, filters, replay, deletion")
PY
)
```

结果为 `PASS 1.19.2 MaxSim, filters, replay, deletion`。没有生成真实图像向量，不能据此判断业务召回、端到端权限或设备容量。
