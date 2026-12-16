import {Knowledge,Retention,Playground} from "./Continuity";
import {Intelligence} from "./Intelligence";
import {ConfigProvider,theme} from "antd";
import {ForecastRisk,Board,Deck,Replay,Daily,CostReport,Recovery,RoutingLab,Signals} from "./Suite";
import { Operations, Requests } from "./ConsoleOps";
import { Patrol, Releases, Settings, CapacityPlan } from "./Management";
import { LiveAlerts } from "./VitalSigns";
import TrendsPanel from "./Trends";
import { Cockpit, Diagnosis } from "./Cockpit";
import RuntimeHealth, { CockpitScore } from "./RuntimeHealth";
import { localEndpoint } from "./endpoints";
import { useState } from "react";
import {
  Alert,
  App,
  Button,
  Form,
  Input,
  InputNumber,
  Popconfirm,
  Select,
  Space,
  Spin,
  Switch,
  Table,
  Tag,
} from "antd";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import axios from "axios";
import "./studio.css";

type Row = Record<string, any>;
type Save = (target: string, value: Row) => Promise<boolean>;
const stamp = (v: string) =>
  new Date(v).toLocaleString("zh-CN", {
    hour12: false,
    timeZone: "Asia/Shanghai",
  });
const cash = (v: number) => (v == null ? "—" : "$" + Number(v).toFixed(8));
const fields: Row = {
  name: "名称",
  version: "版本",
  actor: "提交人",
  created: "记录时间",
  kind: "规则",
  action: "处理",
  request_id: "请求编号",
  model: "模型",
  provider: "渠道",
  revision: "版本",
  category: "题型",
  calls: "请求",
  errors: "错误",
  hits: "复用",
  p95: "P95 ms",
  first_ms: "平均首字 ms",
  saved: "缓存毛节约",
  usd: "已估费用",
  unknown: "未计价生成",
  month: "月份",
  department: "部门",
  pending: "冻结",
  unresolved: "待核",
  unit: "成功单位成本",
  node: "网关",
  status: "HTTP",
  reason: "依据",
  policy: "策略",
  first_seen: "首次",
  last_seen: "最近",
  categories: "涉及题型",
  state: "状态",
  wait_type: "等待类型",
  wait_event: "等待事件",
  sessions: "连接数",
  blocked: "锁等待",
  active_ms: "最长活跃 ms",
  priority: "优先级",
  batches: "批次",
  waiting: "排队",
  running: "执行",
  failed: "失败",
  uncertain: "待确认",
  age: "最久等待 s",
  units: "工作量",
  online: "在线",
  workers: "在线进程",
  queued: "共享排队",
  backlog: "待上报",
  seen: "最后心跳",
  correct: "正确",
  total: "总题数",
  accuracy: "正确率",
  invalid: "无效包",
  priced: "已核价包",
  packs: "总包",
  duration: "总耗时 ms",
  stage: "方向",
  expected: "参考",
  actual: "候选结果",
  split: "分组",
  question: "题目",
  result: "结果",
  source: "来源",
  outcome: "终态",
  label: "名称",
};
function grid(rows: Row[], keys: string, action?: (r: Row) => React.ReactNode) {
  const columns: any[] = keys
    .split(" ")
    .map((k) => ({
      title: fields[k] || k,
      dataIndex: k,
      sorter: (a: Row, b: Row) =>
        typeof a[k] === "number"
          ? a[k] - b[k]
          : String(a[k]).localeCompare(String(b[k])),
      render: (v: any) =>
        v == null ? (
          "—"
        ) : typeof v === "boolean" ? (
          <Tag color={v ? "green" : "orange"}>{v ? "是" : "否"}</Tag>
        ) : ["first_seen", "last_seen", "created", "seen"].includes(k) ? (
          stamp(v)
        ) : ["usd", "unit", "pending", "saved"].includes(k) ? (
          cash(v)
        ) : (
          <span title={String(v)}>
            {String(v).length > 55 ? String(v).slice(0, 52) + "…" : String(v)}
          </span>
        ),
    }));
  if (action)
    columns.unshift({ title: "操作", render: (_: any, r: Row) => action(r) });
  return (
    <Table
      size="small"
      columns={columns}
      rowKey={(_, i) => String(i)}
      dataSource={rows}
      pagination={
        rows.length > 8 ? { pageSize: 8, showSizeChanger: false } : false
      }
      scroll={{ x: "max-content" }}
      locale={{ emptyText: "此范围暂无记录" }}
    />
  );
}
function exportReport(rows: Row[], name: string) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(rows, null, 2)], { type: "application/json" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = name + ".json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
const labels: Row = {
  PII: "敏感信息",
  INJECTION: "注入特征",
  OUTPUT: "输出检查",
  OUTBOUND: "外发限制",
  MODEL: "模型限制",
  LIMIT: "配额",
  DUPLICATE: "幂等重复",
  OBSERVE: "观察",
  MASK: "脱敏",
  BLOCK: "拒绝",
};
function Guard({
  data,
  project,
  save,
  busy,
  path,
}: {
  data: Row;
  project: Row;
  save: Save;
  busy: boolean;
  path: string;
}) {
  const [form] = Form.useForm();
  const old = data.guard;
  const options = [...new Set<string>(project.models.map((x: Row) => x.model))];
  const [kind, setKind] = useState<string>();
  const rows = data.events.filter((x: Row) => !kind || kind === x.kind);
  const events = (
    <section>
      <div className="line">
        <h2>最近 100 条安全事件</h2>
        <Select
          aria-label="按规则筛选"
          placeholder="全部规则"
          allowClear
          value={kind}
          onChange={setKind}
          options={Object.keys(labels)
            .slice(0, 7)
            .map((value) => ({ value, label: labels[value] }))}
        />
      </div>
      <p>只记录规则、动作和请求编号。准入前拦截的请求没有用量记录。</p>
      {grid(
        rows.map((x: Row) => ({
          ...x,
          kind: labels[x.kind],
          action: labels[x.action],
        })),
        "created kind action request_id",
        (x) => (
          <Link to={"/usage?trace=" + x.request_id}>定位</Link>
        ),
      )}
    </section>
  );
  if (path === "/risks") return events;
  const security = path === "/security";
  return (
    <>
      {!security && (
        <section>
          <h2>渠道与虚拟模型</h2>
          <p>
            nexus-chat 当前绑定 {project.history[0].provider} /{" "}
            {project.history[0].model}。当前运行配置为 {project.enabled}。
            <Link to="/models">管理发布</Link>
          </p>
          {grid(project.models, "provider model created")}
          <p>
            DeepSeek、Gemini、Anthropic
            兼容渠道仅开放隔离手动联调。每个渠道可在服务环境配置三个凭据槽。控制台不接收密钥。
          </p>
        </section>
      )}
      <section>
        <div className="line">
          <h2>{security ? "输入与输出保护" : "共享限流与选路"}</h2>
          <Tag>策略 v{old.version || 0}</Tag>
        </div>
        <Form
          form={form}
          layout="vertical"
          initialValues={{
            version: 0,
            mode: "OBSERVE",
            injection: false,
            inspect: false,
            outbound: true,
            keyRpm: 0,
            modelRpm: 0,
            preference: "BALANCED",
            ...old,
            allow: old.allow?.split(",").filter(Boolean) || [],
          }}
          onFinish={() => {
            const {
              version,
              mode,
              outbound,
              injection,
              inspect,
              keyRpm,
              modelRpm,
              preference,
              allow,
            } = form.getFieldsValue(true);
            void save("/governance/guard", {
              version,
              mode,
              outbound,
              injection,
              inspect,
              keyRpm,
              modelRpm,
              preference,
              allow: allow.join(","),
            });
          }}
        >
          {security ? (
            <>
              <p>
                规则覆盖常见手机号、邮箱、连续证件或卡号、部分令牌格式。使用前请评估误判。输出检查会拒绝流式请求并跳过缓存。
              </p>
              <Form.Item label="敏感信息" name="mode">
                <Select
                  options={["OBSERVE", "MASK", "BLOCK"].map((value) => ({
                    value,
                    label: labels[value],
                  }))}
                />
              </Form.Item>
              <div className="split">
                {Object.entries({
                  outbound: "允许云端外发",
                  injection: "拦截已知注入特征",
                  inspect: "启用非流式输出检查",
                }).map(([key, title]) => (
                  <Form.Item
                    key={key}
                    name={key}
                    label={title}
                    valuePropName="checked"
                  >
                    <Switch />
                  </Form.Item>
                ))}
              </div>
              <Form.Item
                name="allow"
                label="允许的模型 ID（留空沿用已发布范围）"
              >
                <Select
                  mode="multiple"
                  options={options.map((value) => ({ value }))}
                />
              </Form.Item>
            </>
          ) : (
            <>
              <p>
                两个网关共享项目内的自然分钟计数。0
                表示该维度不限，原有项目预算和并发限制仍生效。
              </p>
              <div className="split">
                {["keyRpm", "modelRpm"].map((k, i) => (
                  <Form.Item
                    key={k}
                    name={k}
                    label={i ? "每模型 RPM" : "每密钥 RPM"}
                    rules={[{ required: true }]}
                  >
                    <InputNumber min={0} max={100000} precision={0} />
                  </Form.Item>
                ))}
              </div>
              <Form.Item name="preference" label="自动路由偏好">
                <Select
                  options={Object.entries({
                    BALANCED: "均衡",
                    QUALITY: "优先质量",
                    COST: "优先费用",
                    LATENCY: "优先延迟",
                  }).map(([value, label]) => ({ value, label }))}
                />
              </Form.Item>
              <p>
                仅影响已批准的候选桶。质量门槛、观察模式和灰度比例继续生效。
              </p>
            </>
          )}
          <Popconfirm
            title="更新本项目策略？同步后将影响新请求。"
            onConfirm={() => form.submit()}
          >
            <Button type="primary" loading={busy}>
              保存网关策略
            </Button>
          </Popconfirm>
        </Form>
      </section>
      {security && events}
    </>
  );
}

function Documents({
  rows,
  save,
  busy,
  dataset,
}: {
  rows: Row[];
  save: Save;
  busy: boolean;
  dataset: boolean;
}) {
  const [name, title] = useState(""),
    [body, edit] = useState(""),
    [vars, fill] = useState<Row>({}),
    [answers, answer] = useState(""),
    [split, choose] = useState("DEV");
  const latest = rows.find((x) => x.name === name);
  const variables = [
    ...new Set([...body.matchAll(/\{\{([a-zA-Z0-9_]+)\}\}/g)].map((m) => m[1])),
  ];
  const rendered = body.replace(
    /\{\{([a-zA-Z0-9_]+)\}\}/g,
    (m, k) => vars[k] || m,
  );
  let cases: Row[] = [],
    scores: Row[] = [],
    error = "";
  if (dataset && body) {
    try {
      const list = JSON.parse(body);
      if (
        !Array.isArray(list) ||
        !list.length ||
        list.some(
          (r) =>
            !r ||
            typeof r.question !== "string" ||
            !["DEV", "HOLDOUT"].includes(r.split) ||
            r.expected == null,
        )
      )
        throw Error();
      cases = list.filter((r) => r.split === split);
      if (answers) {
        const values = JSON.parse(answers);
        if (!Array.isArray(values) || values.length !== cases.length)
          throw Error();
        scores = cases.map((r, i) => ({
          ...r,
          question: r.question,
          expected: JSON.stringify(r.expected),
          actual: JSON.stringify(values[i]),
          result:
            JSON.stringify(r.expected) === JSON.stringify(values[i])
              ? "命中"
              : "不符",
        }));
      }
    } catch {
      error = "核对样本数组和答案数组。候选答案数量须等于当前分组题数。";
    }
  }
  return (
    <>
      <section>
        <h2>{dataset ? "数据集编辑" : "模板编辑与预览"}</h2>
        <p>
          {dataset
            ? "每项填写 question、expected 和 split。分组使用 DEV 或 HOLDOUT，同一版本禁止重复题面。"
            : "变量格式为 {{topic}}。只保存模板，变量值留在浏览器。发布前请检查渲染结果。"}
        </p>
        <Input
          aria-label="版本名称"
          placeholder="名称，支持中英文、数字、下划线和短横线"
          maxLength={48}
          value={name}
          onChange={(e) => title(e.target.value)}
        />
        <Input.TextArea
          aria-label="版本正文"
          rows={6}
          value={body}
          maxLength={dataset ? 64000 : 1200}
          onChange={(e) => {
            edit(e.target.value);
            answer("");
          }}
          placeholder={
            dataset
              ? '[{"question":"问题","expected":"参考答案","split":"DEV"}]'
              : "给 {{audience}} 介绍 {{topic}}"
          }
        />
        <Space wrap>
          <Button
            type="primary"
            loading={busy}
            disabled={!body.trim() || !name.trim() || !!error}
            onClick={() =>
              save("/governance/documents", {
                kind: dataset ? "DATASET" : "PROMPT",
                version: latest?.version || 0,
                name,
                body,
              })
            }
          >
            保存新版本
          </Button>
          <span>下一版本 v{(latest?.version || 0) + 1}</span>
        </Space>
        {error && <Alert type="warning" message={error} />}
        {!dataset && body && (
          <>
            <div className="split">
              {variables.map((k) => (
                <Input
                  key={k}
                  aria-label={k}
                  placeholder={k}
                  value={vars[k] || ""}
                  onChange={(e) => fill({ ...vars, [k]: e.target.value })}
                />
              ))}
            </div>
            <h3>渲染结果</h3>
            <pre>{rendered}</pre>
            <Space wrap>
              <Button
                disabled={variables.some((k) => !vars[k])}
                onClick={() => navigator.clipboard.writeText(rendered)}
              >
                复制结果
              </Button>
              <Link to="/prompts">版本对比与灰度发布</Link>
              <Link to="/chat">在线调试</Link>
            </Space>
          </>
        )}
        {dataset && (
          <>
            <h3>离线逐题核对</h3>
            <p>
              候选答案按当前分组原始顺序输入。此处按 JSON
              序列化结果严格比较，结果不参与发布门禁。
            </p>
            <Select
              aria-label="评测分组"
              options={[
                { value: "DEV", label: "开发集" },
                { value: "HOLDOUT", label: "留出集" },
              ]}
              value={split}
              onChange={(v) => {
                choose(v);
                answer("");
              }}
            />
            <Input.TextArea
              value={answers}
              placeholder="候选答案 JSON 数组"
              onChange={(e) => answer(e.target.value)}
            />
            <p>
              {cases.length} 题{" "}
              {scores.length > 0 &&
                "· 命中 " +
                  scores.filter((x) => x.result === "命中").length +
                  " 题"}
            </p>
            {scores.length > 0 &&
              grid(scores, "question expected actual result")}
          </>
        )}
      </section>
      <section>
        <h2>历史版本</h2>
        <p>载入将替换当前草稿，保存时追加新版本。</p>
        {grid(rows, "name version actor created", (r) => (
          <Popconfirm
            title="载入该版本并替换当前草稿？"
            onConfirm={() => {
              title(r.name);
              edit(r.body);
              fill({});
              answer("");
            }}
          >
            <Button size="small">载入</Button>
          </Popconfirm>
        ))}
      </section>
    </>
  );
}

function Planner() {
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
function Benchmark({ data, ranking }: { data: Row; ranking: boolean }) {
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
function Topology({ data }: { data: Row }) {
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
function Latency({ items }: { items: Row[] }) {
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
function Developer({ project }: { project: Row }) {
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
  const sample =
    language === "Python"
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
      <p>只在服务端注入 NEXUS_KEY。真实渠道会产生费用。示例不会自动执行。</p>
      <Select
        value={language}
        onChange={set}
        options={["Python", "Node.js"].map((value) => ({ value }))}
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
function Drills({ data }: { data: Row }) {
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
const sources: Record<string, string> = {
  "/recovery": "/suite/recovery",
  "/patrol": "/patrol",
  "/releases": "/governance/releases",
  "/capacity": "/governance/capacity",
  "/settings": "/governance/settings",
  "/risks": "/governance/guard",
  "/security": "/governance/guard",
  "/channels": "/governance/guard",
  "/datasets": "/governance/datasets",
  "/templates": "/governance/templates",
  "/catalog": "/governance/performance",
  "/finops": "/governance/costs",
  "/cockpit": "/governance/cockpit",
  "/diagnosis": "/governance/diagnosis",
  "/queue": "/ops/live",
  "/latency": "/ops/incidents",
  "/topology": "/platform",
  "/simulate": "/platform",
  "/ranking": "/platform",
  "/drills": "/ops/live",
};
export default function Studio({
  path,
  base,
  auth,
  project,
}: {
  path: string;
  base: string;
  auth: string;
  project: Row;
}) {
  const [busy, lock] = useState(false);
  const [dark,toggle]=useState(()=>{try{return path==="/cockpit"&&localStorage.getItem("ops.dark")==="1"}catch{return false}});
  const { message } = App.useApp();
  const headers = { Authorization: auth, "X-Nexus": "console" };
  const source = sources[path];
  const q = useQuery({
    queryKey: ["studio", base, path],
    enabled: !!source,
    refetchOnWindowFocus: false,
    retry: (attempt, error) =>
      attempt < 1 &&
      axios.isAxiosError(error) &&
      (!error.response || error.response.status >= 500),
    refetchInterval: ["/recovery","/patrol","/releases","/settings","/capacity"].includes(path) ? 30000 : ["/topology", "/queue", "/cockpit"].includes(path) ? 10000 : false,
    queryFn: async ({ signal }) =>
      (await axios.get(base + source, { headers, signal, timeout: 10000 }))
        .data,
  });
  const save: Save = async (target, body) => {
    if (busy) return false;
    lock(true);
    try {
      await axios.post(base + target, body, { headers, timeout: 10000 });
      message.success("保存成功");
      await q.refetch();
      return true;
    } catch (e: any) {
      const code = e.response?.status;
      message.error(
        code === 409
          ? "版本已变更，请保留草稿并刷新后合并"
          : code === 400
            ? "内容不符合要求，请检查名称、范围和样本重复"
            : code === 403
              ? "权限不足，请核对项目"
              : "提交结果未知，请先核对历史记录",
      );
      return false;
    } finally {
      lock(false);
    }
  };
  const d = q.data;
  function content() {
    if(path==="/monthly")return <CostReport base={base} auth={auth}/>;
    if(path==="/lab-routing")return <RoutingLab base={base} auth={auth}/>;
    if (path === "/planner") return <Planner />;
    if (path === "/developer") return <><Developer project={project}/><Playground/></>;
    if (q.isError)
      return (
        <Alert
          type="error"
          message="项目数据读取失败"
          action={<Button onClick={() => q.refetch()}>重试</Button>}
        />
      );
    if (!d) return <Spin />;
    switch (path) {
      case "/recovery":return <Recovery key={d.plan.version} data={d} base={base} auth={auth}/>;
      case "/patrol": return <><Patrol data={d} base={base} auth={auth} download={()=>exportReport([d],"patrol")}/><Daily base={base} auth={auth}/></>;
      case "/settings": return <><Settings data={d}/><Retention base={base} auth={auth}/><Operations key={base} base={base} auth={auth} data={d}/></>;
      case "/releases": return <Releases data={d}/>;
      case "/capacity": return <><CapacityPlan data={d}/><ForecastRisk base={base} auth={auth}/></>;
      case "/cockpit":
        return <>
          <Cockpit dark={dark} onTheme={()=>{toggle(!dark);try{localStorage.setItem("ops.dark",dark?"0":"1")}catch{}}} data={d} refresh={() => q.refetch()} loading={q.isFetching}/>
          <CockpitScore base={base}/>
          <LiveAlerts base={base} auth={auth}/>
          <Deck base={base} panels={[
            <TrendsPanel base={base} auth={auth}/>,<Board base={base} auth={auth}/>,
            <Replay base={base} auth={auth}/>,<Requests base={base} auth={auth}/>,
            <RuntimeHealth base={base} auth={auth} detail={false}/>,<Intelligence base={base} auth={auth}/>
          ]}/>
        </>;
      case "/topology":
        return <><Topology data={d} /><RuntimeHealth base={base} auth={auth} detail={false} /></>;
      case "/security":
      case "/channels":
      case "/risks":
        return (
          <Guard
            key={d.guard.version || 0}
            data={d}
            {...{ path, project, save, busy }}
          />
        );
      case "/datasets":
      case "/templates":
        return (
          <Documents
            rows={d}
            dataset={path === "/datasets"}
            {...{ save, busy }}
          />
        );
      case "/simulate":
      case "/ranking":
        return <Benchmark data={d} ranking={path === "/ranking"} />;
      case "/drills":
        return <Drills data={d} />;
      case "/latency":
        return (
          <Latency
            items={d.diagnostics.map((r: Row) => ({
              ...r,
              stage: r.diagnosis,
            }))}
          />
        );
      case "/catalog":
        return (
          <section>
            <h2>近 7 天模型与题型</h2>
            <p>对照服务耗时、缓存复用和已估费用。不同任务构成会影响对比。</p>
            {grid(
              d,
              "model category calls errors first_ms p95 hits saved usd unknown",
            )}
          </section>
        );
      case "/queue":
        return (
          <>
            <section>
              <h2>按优先级查看批任务</h2>
              <p>每 10 秒刷新。结果未知的任务请先核账，避免重复调用。</p>
              {grid(
                d.lanes,
                "priority batches units waiting running failed uncertain age",
              )}
              <Link to="/chat">管理自己的批量任务</Link>
            </section>
            <section>
              <h2>执行进程</h2>
              {grid(d.nodes, "node online workers queued seen")}
            </section>
          </>
        );
      case "/finops":
        return (
          <section>
            <div className="line">
              <h2>近 6 个 UTC 自然月</h2>
              <Button
                disabled={!d.length}
                onClick={() => exportReport(d, "monthly-cost")}
              >
                导出分摊表
              </Button>
            </div>
            <p>
              按密钥当前部门和模型分摊。最多 300
              行，有待核费用时不显示成功单位成本。
              <Link to="/billing">核对账单</Link>
            </p>
            {grid(
              d.map((r: Row) => ({ ...r, unit: r.unresolved ? null : r.unit })),
              "month department model calls usd pending unresolved unit",
            )}
          </section>
        );
      case "/diagnosis":
        return (
          <>
            {d.evidence && <><Knowledge base={base} auth={auth} rows={d.evidence}/><Signals rows={d.evidence}/><Diagnosis rows={d.evidence} /></>}
            <RuntimeHealth base={base} auth={auth} detail />
            <section>
              <div className="line">
                <h2>近 7 天失败聚类</h2>
                <Button
                  onClick={() =>
                    exportReport(
                      [{ time: new Date().toISOString(), ...d }],
                      "incident-report",
                    )
                  }
                >
                  导出故障报告
                </Button>
              </div>
              <p>
                按网关、模型、状态码和策略版本汇总。
                <Link to="/latency">查看耗时分解</Link>
              </p>
              {grid(
                d.clusters,
                "node model status policy reason calls categories first_seen last_seen",
              )}
            </section>
            <section>
              <h2>共享数据库等待情况</h2>
              <p>
                当前采样，不展示连接串和 SQL
                正文。锁等待时优先核对阻塞事务，再判断是否扩容。
              </p>
              {grid(
                d.database,
                "state wait_type wait_event sessions blocked active_ms",
              )}
            </section>
          </>
        );
    }
  }
  return (
    <div key={path} className={dark?"studio night":"studio"} data-studio={path}>
      <ConfigProvider theme={{algorithm:dark?theme.darkAlgorithm:theme.defaultAlgorithm}}>{content()}</ConfigProvider>
    </div>
  );
}
