import {useState} from "react";
import {Link} from "react-router-dom";
import {Alert,Button,Input,InputNumber,Select,Space} from "antd";
import {localEndpoint} from "./endpoints";
import {grid,stamp,cash,exportReport,type Row} from "./StudioTable";

export function Planner() {
  const [values, set] = useState<Row>({
    layers: 32,
    heads: 8,
    dim: 128,
    context: 4096,
    slots: 4,
    tp: 2,
    pp: 1,
    bytes: 2,
    weights: 12000,
    workspace: 1800,
    memory: 12000,
  });
  const {
    layers,
    heads,
    dim,
    context,
    slots,
    tp,
    pp,
    bytes,
    weights,
    workspace,
    memory,
  } = values;
  const kv =
    (2 *
      (layers / pp) *
      (heads / tp) *
      dim *
      bytes *
      Math.ceil(context / 16) *
      16) /
    1048576;
  const fixed = Math.ceil(weights / (tp * pp)) + workspace,
    needed = fixed + Math.ceil(kv * slots);
  return (
    <section>
      <h2>KV Cache 与并行容量</h2>
      <p>
        初始值为试算参数。请填写实测权重和单卡可用显存。按 16 Token
        对齐，不将前缀复用计入保底容量。
      </p>
      <div className="parameters">
        {Object.entries({
          layers: "层数",
          heads: "KV 头数",
          dim: "头维度",
          context: "上下文 Token",
          slots: "并发数",
          tp: "张量并行 TP",
          pp: "流水并行 PP",
          bytes: "KV 元素字节",
          weights: "权重总 MiB",
          workspace: "单卡工作区 MiB",
          memory: "单卡可用 MiB",
        }).map(([k, label]) => (
          <label key={k}>
            {label}
            <InputNumber
              aria-label={label}
              min={1}
              max={1048576}
              precision={0}
              value={values[k]}
              onChange={(v) => v && set({ ...values, [k]: v })}
            />
          </label>
        ))}
      </div>
      {layers % pp || heads % tp ? (
        <Alert
          type="warning"
          message="请确保层数可被 PP 整除，KV 头数可被 TP 整除"
        />
      ) : (
        <>
          <Alert
            type={needed <= memory ? "success" : "warning"}
            message={
              "每副本 " +
              tp * pp +
              " 张卡 · 每卡需求 " +
              needed.toLocaleString() +
              " MiB · 余量 " +
              (memory - needed).toLocaleString() +
              " MiB"
            }
          />
          <p>
            单序列 KV 约 {kv.toFixed(2)} MiB，理论并发上限{" "}
            {Math.max(0, Math.floor((memory - fixed) / kv))}
            。需另外留出滚动更新副本。
          </p>
          <p>
            将 KV 元素降到 1 字节时，每卡预计节省{" "}
            {Math.ceil(kv * slots * (1 - 1 / bytes))} MiB。精度损失需另行评测。
          </p>
        </>
      )}
      <Link to="/cluster">查看实际算力资源</Link>
    </section>
  );
}
export function Benchmark({ data, ranking }: { data: Row; ranking: boolean }) {
  const [run, set] = useState<string>(),
    [gap, adjust] = useState(2);
  const id = run || data.datasets[0]?.id;
  const rows: Row[] = data.scores.filter((r: Row) => r.id === id);
  const baseline = rows.filter((x) => x.model === "gpt-4.1");
  const selected = baseline.map((x) => {
    const y = rows.find(
      (r) => r.model === "gpt-4.1-mini" && r.category === x.category,
    );
    return y &&
      x.total === y.total &&
      y.total > 0 &&
      !x.invalid &&
      !y.invalid &&
      x.priced === x.packs &&
      y.priced === y.packs &&
      y.usd < x.usd &&
      (100 * (x.correct - y.correct)) / x.total <= gap
      ? y
      : x;
  });
  function total(list: Row[], key: string) {
    return list.reduce((a, x) => a + Number(x[key] || 0), 0);
  }
  const summary = [...new Set(rows.map((x) => x.model))]
    .map((model) => {
      const group = rows.filter((x) => x.model === model);
      return {
        model,
        correct: total(group, "correct"),
        total: total(group, "total"),
        accuracy: +(
          (100 * total(group, "correct")) /
          total(group, "total")
        ).toFixed(2),
        invalid: total(group, "invalid"),
        priced: total(group, "priced"),
        packs: total(group, "packs"),
        usd: total(group, "usd"),
      };
    })
    .sort((a, b) => b.accuracy - a.accuracy);
  return (
    <section>
      <div className="line">
        <h2>{ranking ? "同卷模型排名" : "候选策略对照"}</h2>
        <Select
          aria-label="选择评测批次"
          value={id}
          onChange={set}
          options={data.datasets.map((x: Row) => ({
            value: x.id,
            label: stamp(x.created) + " · " + x.digest.slice(0, 8),
          }))}
        />
      </div>
      {!rows.length ? (
        <Alert message="当前项目暂无可用的成对评测" />
      ) : ranking ? (
        <>
          <p>按相同批次的逐题正确率 (%) 排序。费用只包含已核价包。</p>
          {grid(
            summary,
            "model accuracy correct total invalid priced packs usd",
          )}
        </>
      ) : (
        <>
          <p>
            每个题型优先保留基线。两侧样本数量一致、没有无效包、全部计价且 mini
            更便宜时才考虑切换。模拟不会修改网关。
          </p>
          <label>
            允许降低 {gap} 个百分点　
            <input
              type="range"
              min={0}
              max={15}
              value={gap}
              onChange={(e) => adjust(+e.target.value)}
            />
          </label>
          <p>
            模拟命中 {total(selected, "correct")} / {total(selected, "total")} ·
            已计价费用 {cash(total(selected, "usd"))} · 预计节省{" "}
            {cash(total(baseline, "usd") - total(selected, "usd"))}
          </p>
          {grid(selected, "category model correct total p95 usd")}
        </>
      )}
    </section>
  );
}
export function Topology({ data }: { data: Row }) {
  const nodes: Row[] = data.nodes;
  return (
    <section>
      <h2>项目调用路径</h2>
      <p>网关心跳来自共享集群，排队数在节点间共享。下游数据按项目统计。</p>
      <div className="flow">
        <b>nexus-chat</b>
        <span>→</span>
        {nodes.map((n) => (
          <b key={n.node}>
            {n.node} · {n.online ? "在线" : "离线"} · v{n.version}
          </b>
        ))}
        <span>→</span>
        <b>缓存 / 模型</b>
      </div>
      {grid(nodes, "node online workers queued backlog seen")}
      <h3>近 24 小时响应来源</h3>
      {grid(data.sources, "source calls saved p95")}
    </section>
  );
}
export function Latency({ items }: { items: Row[] }) {
  const [needle, set] = useState("");
  return (
    <section>
      <h2>请求耗时分解</h2>
      <p>
        最近 24
        小时的失败和慢请求。蓝色为排队，绿色为准入，橙色为等待响应头，灰色为其他耗时。缺少计时的阶段不作推断。
      </p>
      <Input.Search
        allowClear
        placeholder="按模型、请求编号或 Trace ID 过滤"
        onChange={(e) => set(e.target.value.trim())}
      />
      {grid(
        items.filter((r) =>
          [r.id, r.trace, r.model].some((v) => v?.includes(needle)),
        ),
        "created model duration stage",
        (r) => (
          <Link to={"/usage?trace=" + r.id}>
            <div className="waterfall" aria-label="查看用量记录">
              {["queue_ms", "admission_ms", "header_ms"].map((k, i) => (
                <i
                  key={k}
                  title={k + " " + (r[k] ?? "—") + " ms"}
                  style={{
                    width: (100 * (r[k] || 0)) / Math.max(1, r.duration) + "%",
                    background: ["#3267d4", "#138779", "#da8620"][i],
                  }}
                />
              ))}
            </div>
            {r.id.slice(0, 12)}
          </Link>
        ),
      )}
    </section>
  );
}
export function Developer({ project }: { project: Row }) {
  const [language, set] = useState("Python");
  const [code,lookup]=useState("429");
  const errors:Record<string,string>={
   "400":"检查消息格式、模型别名与上下文长度。",
   "401":"检查服务端密钥及到期时间，避免把密钥写入日志。",
   "403":"检查所属项目、模型白名单、隐私规则与访问权限。",
   "409":"按原幂等键查询回执，核对请求正文是否发生变化。",
   "429":"检查 Retry-After、日预算、并发和模型配额。预算耗尽时停止提交。",
   "502":"检查上游响应和输出审查结果，先核对用量。",
   "503":"核对网关、策略租约、数据库和上游熔断状态。",
   "504":"先查询请求回执，确认上游是否完成，避免重复收费。"
  };
  const active=project.history?.[0];
  const sample = language === "Java 21"
    ? String.raw`import java.net.URI;
import java.net.http.*;
import java.time.Duration;
import java.util.UUID;

class NexusExample {
  public static void main(String[] args) throws Exception {
    var key = System.getenv("NEXUS_KEY");
    if (key == null || key.isBlank()) throw new IllegalStateException("缺少 NEXUS_KEY");
    var operation = UUID.randomUUID().toString();
    var body = """
        {"model":"nexus-chat","messages":[{"role":"user","content":"你好"}],"max_tokens":32}
        """;
    var req = HttpRequest.newBuilder(URI.create("http://127.0.0.1:19120/v1/chat/completions"))
        .timeout(Duration.ofSeconds(35))
        .header("Content-Type", "application/json")
        .header("Authorization", "Bearer " + key)
        .header("Idempotency-Key", operation)
        .POST(HttpRequest.BodyPublishers.ofString(body)).build();
    try (var client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5)).build()) {
      var res = client.send(req, HttpResponse.BodyHandlers.ofString());
      var id = res.headers().firstValue("X-Request-Id").orElse("unknown");
      System.out.println(res.statusCode() + " " + id);
    }
  }
}`
    : language === "Python"
      ? [
          "import os, uuid, requests",
          'response = requests.post("http://127.0.0.1:19120/v1/chat/completions",',
          '    headers={"Authorization": "Bearer " + os.environ["NEXUS_KEY"],',
          '             "Idempotency-Key": str(uuid.uuid4())},',
          '    json={"model":"nexus-chat","messages":[{"role":"user","content":"你好"}],"max_tokens":32},',
          "    timeout=35)",
          "response.raise_for_status()",
          "print(response.json())",
        ].join("\n")
      : [
          'const response = await fetch("http://127.0.0.1:19120/v1/chat/completions", {',
          '  method: "POST",',
          '  headers: {Authorization: "Bearer " + process.env.NEXUS_KEY,',
          '    "Content-Type":"application/json", "Idempotency-Key":crypto.randomUUID()},',
          '  body: JSON.stringify({model:"nexus-chat", messages:[{role:"user",content:"你好"}],max_tokens:32})',
          "})",
          "console.log(response.status, await response.json())",
        ].join("\n");
  return (
    <section>
      <h2>调用统一入口</h2>
      {active && <p>当前项目 · {active.model} · v{active.revision} · {active.baseline ? "灰度 "+active.percent+"%" : "稳定路由"}</p>}
      <p>只在服务端注入 NEXUS_KEY。真实渠道会产生费用。示例不会自动执行。</p>
      <Select
        value={language}
        onChange={set}
        aria-label="示例语言" options={["Python", "Node.js", "Java 21"].map((value) => ({ value }))}
      />
      <pre>{project.live ? sample.replaceAll("http://127.0.0.1:19120",localEndpoint("20")) : sample.replace("19120", "19102")}</pre>
      <h3>错误码查询</h3>
      <label>HTTP 状态　<select aria-label="HTTP 状态" value={code} onChange={e=>lookup(e.target.value)}>{Object.keys(errors).map(k=><option key={k}>{k}</option>)}</select></label>
      <p aria-live="polite">{errors[code]}</p>
      <h3>重试与追踪</h3>
      <p>
        业务操作首次请求前保存幂等键，重试时复用。重复请求返回 409 与
        X-Original-Request-Id。429 时遵循
        Retry-After。超时后先核对请求记录，避免以新编号重复扣费。
      </p>
      <p>
        使用 X-Nexus-Route: auto 请求自动路由。流式请求使用
        stream=true，必须收到 [DONE] 才算完整。
      </p>
      <Space wrap>
        <Link to="/chat">在线调试</Link>
        <Link to="/usage">查找请求</Link>
      </Space>
    </section>
  );
}
export function Drills({ data }: { data: Row }) {
  const [lost, remove] = useState<string>(),
    [result, set] = useState<Row>();
  const online: Row[] = data.nodes.filter((n: Row) => n.online);
  function run() {
    const survivors = online.filter((n) => n.node !== lost);
    const passed =
      survivors.length > 0 &&
      survivors.every(
        (n) => n.workers >= 2 && n.version === online[0].version && !n.backlog,
      );
    set({
      time: new Date().toISOString(),
      lost,
      passed,
      nodes: data.nodes,
      lanes: data.lanes,
    });
  }
  return (
    <section>
      <h2>单网关退出预演</h2>
      <p>
        用当前心跳计算可用节点、版本和积压。只模拟摘除，不关闭进程或迁移流量。真实隔离演练使用
        tests/ha-drill.sh。
      </p>
      <Space wrap>
        <Select
          aria-label="模拟退出网关"
          placeholder="选择网关"
          value={lost}
          onChange={(v) => {
            remove(v);
            set(undefined);
          }}
          options={online.map((n) => ({
            value: n.node,
            label: "网关 " + n.node,
          }))}
        />
        <Button
          type="primary"
          disabled={!online.some((n) => n.node === lost)}
          onClick={run}
        >
          运行预演
        </Button>
      </Space>
      {result && (
        <>
          <Alert
            type={result.passed ? "success" : "warning"}
            message={
              result.passed
                ? "保留网关满足预演条件"
                : "剩余网关、版本、工作节点或积压条件不满足"
            }
          />
          <Button onClick={() => exportReport([result], "gateway-drill")}>
            导出预演记录
          </Button>
        </>
      )}
      {grid(data.nodes, "node online version workers backlog seen")}
    </section>
  );
}
