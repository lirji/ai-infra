import {Workbench} from "./Workbench";
import { Ballots, Charge, Advice } from "./Assurance";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Alert,
  Popconfirm,
  App,
  Button,
  Input,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  Spin,
} from "antd";
import { Link } from "react-router-dom";
import axios from "axios";
import "./operations.css";
type Row = Record<string, any>;
const money = (n: number) =>
  n == null
    ? "—"
    : "$" +
      Number(n)
        .toFixed(9)
        .replace(/0{1,6}$/, "");
const time = (s: string) =>
  new Date(s).toLocaleString("zh-CN", { hour12: false });
const labels: Row = {
  unit_cost:"每次成功成本", open_count:"同日同模型待核", check_reason:"核对依据",
  upstream_status:"上游 HTTP", duration:"耗时 ms", diagnosis:"排查方向",
  queue_ms:"排队 ms", admission_ms:"准入 ms", header_ms:"响应头 ms",
  policy:"路由版本", run_no:"批次", full_hits:"4.1 正确", mini_hits:"mini 正确",
  auto_hits:"自动正确", fingerprint:"题库指纹",
  cluster_id: "语义簇",
  cache_task: "意图",
  variants: "问法数",
  hits: "命中",
  blocked: "拦截 / 标记",
  client_tag: "自报用户摘要",
  usual: "历史均值",
  tokens: "Token",
  approved: "审批时间",
  note: "审批依据",
  exceptions: "异常行",
  lines: "明细数",
  incomplete: "资料不全",
  differences: "金额不符",
  missing_invoice: "缺账单",
  missing_estimate: "缺估算",
  invoice: "账单 USD",
  similarity: "相似度",
  threshold: "实际阈值",
  topic_hash: "主题簇",
  rejected_by: "标记人",
  amount: "已估 USD",
  pending: "冻结 USD",
  principal: "负责人",
  department: "部门",
  label: "密钥",
  key_id: "密钥 ID",
  model: "模型",
  calls: "请求",
  unresolved: "待核",
  billed: "UTC 日期",
  estimate: "估算 USD",
  usd: "金额 USD",
  delta: "差额 USD",
  kind: "类型",
  status: "状态",
  outcome: "结果",
  started: "发起时间",
  actor: "操作人",
  action: "动作",
  created: "时间",
  target: "对象",
  version: "版本",
  rule: "规则",
  opened: "认领时间",
  stage: "进度",
  resolution: "处理记录",
  seconds: "处理秒数",
  priority: "优先级",
  batches: "批次",
  waiting: "等待",
  running: "执行",
  uncertain: "未知",
  failed: "失败",
  age: "最长等待 s",
  node: "网关",
  source: "来源",
  errors: "错误",
  ms: "平均 ms",
  saved: "节省 USD",
  category: "题型",
  proposed: "建议模型",
  reason: "依据",
  prompt: "提示词版本",
  total: "题数",
  correct: "正确",
  invalid: "格式错误",
  p95: "每包 P95 ms",
  priced: "已计价包",
  baseline: "前七日均值",
  expires: "失效时间",
  revoked: "已撤销",
};
function grid(
  rows: Row[],
  fields: string,
  action?: (r: Row) => React.ReactNode,
) {
  const cols = fields.split(" ");
  return (
    <Table
      size="small"
      rowKey="idx"
      dataSource={rows.map((r, i) => ({ ...r, idx: i }))}
      pagination={
        rows.length > 8 ? { pageSize: 8, showSizeChanger: false } : false
      }
      scroll={{ x: "max-content" }}
      locale={{ emptyText: "当前范围暂无记录" }}
      columns={[
        ...cols.map((k) => ({
          title: labels[k] || k,
          dataIndex: k,
          sorter: (a: Row, b: Row) =>
            typeof a[k] === "number"
              ? a[k] - b[k]
              : String(a[k]).localeCompare(String(b[k])),
          render: (v: any) =>
            v == null ? (
              "—"
            ) : typeof v === "boolean" ? (
              v ? (
                "是"
              ) : (
                "否"
              )
            ) : ["started", "opened", "created", "expires"].includes(k) &&
              typeof v === "string" ? (
              time(v)
            ) : k === "status" ? (
              <Tag
                color={
                  v === "MATCH"
                    ? "green"
                    : v === "DIFFERENCE"
                      ? "red"
                      : "orange"
                }
              >
                {{
                  MATCH: "已匹配",
                  INCOMPLETE: "资料不全",
                  DIFFERENCE: "金额不符",
                }[String(v)] || v}
              </Tag>
            ) : k === "billed" ? (
              String(v).slice(0, 10)
            ) : k === "priority" ? (
              v ? (
                "优先"
              ) : (
                "普通"
              )
            ) : [
                "unit_cost",
                "amount",
                "saved",
                "usd",
                "invoice",
                "estimate",
                "baseline",
                "delta",
                "pending",
              ].includes(k) ? (
              money(v)
            ) : k === "id" || k === "key_id" ? (
              <span title={v}>{v.slice(0, 12)}</span>
            ) : (
              String(v)
            ),
        })),
        ...(action
          ? [{ title: "操作", render: (_: any, r: Row) => action(r) }]
          : []),
      ]}
    />
  );
}
function Capacity({points}:{points:Row[]}) {
  const [growth,setGrowth]=useState(25);
  const history=points.slice(0,-1);
  if(!history.some(p=>p.service_ms>0))return <p>暂无完整分钟的生成耗时，暂不估算容量。</p>;
  const peak=Math.max(...history.map(p=>p.service_ms))/60000;
  const slots=Math.ceil(peak*(1+growth/100)/0.7);
  return <details>
    <summary>容量估算 · 峰值分钟平均并发 {peak.toFixed(2)}</summary>
    <label>预计流量增长 {growth}%　
      <input aria-label="预计流量增长" type="range" min={0} max={200} step={5}
        value={growth} onChange={e=>setGrowth(Number(e.target.value))}/>
    </label>
    <p>按 70% 目标利用率预留 {slots} 个生成槽，约需 {Math.ceil(slots/8)} 个八槽网关。</p>
    <p>按本项目最近 59 个完整分钟的请求耗时总和折算。未计入秒级突发、其他项目和上游配额，不会自动扩缩容。</p>
  </details>
}

function Diagnostics({rows}:{rows:Row[]}) {
  const [item,select]=useState<Row>();
  return <section>
    <h2>慢请求与失败定位</h2>
    <p>近 24 小时优先列出失败请求，再按耗时展示至少 1 秒的请求，最多 50 条。关联操作仅供排查。</p>
    {grid(rows,"created node model status duration diagnosis",r=><Button size="small" onClick={()=>select(r)}>回放链路</Button>)}
    <Modal title="请求链路回放" open={!!item} footer={null} onCancel={()=>select(undefined)}>
      {item&&<>
        <p>网关 {item.node} · 路由 v{item.policy} · {item.reason}</p>
        <p>排队 {item.queue_ms??"—"} ms → 准入 {item.admission_ms??"—"} ms → 等待响应头 {item.header_ms??"—"} ms</p>
        <p>上游 HTTP {item.upstream_status??"—"} · 网关 HTTP {item.status} · 总耗时 {item.duration} ms</p>
        <p>记录前 5 分钟内最近操作　{item.action ? item.action+" · v"+item.version : "未发现"}</p>
        <p style={{overflowWrap:"anywhere"}}>Trace ID　{item.trace||"—"}</p>
        <Link to={"/usage?trace="+item.id}>定位用量记录</Link>
        <p>只读回放，不重发请求。准入前拒绝可能没有用量记录。</p>
      </>}
    </Modal>
  </section>
}

function Pulse({ d, path }: { d: Row; path: string }) {
  const [metric, set] = useState("calls"),
    [hover, focus] = useState<number>();
  const points: Row[] = d.points;
  const current = points[hover ?? points.length - 2];
  const metrics = [
    ["calls", "QPS"],
    ["tokens", "Token / min"],
    ["p95", "P95 · ms"],
    ["ttft", "首字中位 · ms"],
    ["errors", "失败数"],
  ];
  const top = Math.max(1, ...points.map((p) => p[metric] || 0));
  const clock = (r: Row) => time(r.bucket).slice(-8, -3);
  return (
    <>
      {path === "/" && (
        <section>
          <div className="opline">
            <h2>实时流量</h2>
            <span>近 60 分钟 · 每 5 秒刷新</span>
          </div>
          <div className="pulse">
            {metrics.map(([k, title]) => (
              <button
                key={k}
                aria-pressed={metric === k}
                onClick={() => set(k)}
              >
                {title}
                <strong>
                  {current[k] == null
                    ? "—"
                    : k === "calls"
                      ? (current[k] / 60).toFixed(2)
                      : current[k].toLocaleString()}
                </strong>
              </button>
            ))}
          </div>
          <div className="opline">
            <span>
              {clock(current)} · {current.calls} 次请求{" "}
              {hover === 59 ? "（当前分钟未结束）" : ""}
            </span>
            <span>
              峰值{" "}
              {metric === "calls"
                ? (top / 60).toFixed(2)
                : Math.max(...points.map((p) => p[metric] || 0))}
            </span>
          </div>
          <div className="minute" onMouseLeave={() => focus(undefined)}>
            {points.map((r, i) => (
              <button
                key={i}
                aria-label={clock(r)}
                title={clock(r) + " · " + (r[metric] ?? "—")}
                onFocus={() => focus(i)}
                onClick={() => focus(i)}
                onMouseEnter={() => focus(i)}
              >
                <i
                  style={{
                    height: Math.max(2, (100 * (r[metric] || 0)) / top) + "%",
                    background:
                      i === (hover ?? 58)
                        ? "#045058"
                        : !r[metric]
                          ? "#cad6e2"
                          : metric === "errors"
                            ? "#cc6247"
                            : "#3780e8",
                  }}
                />
              </button>
            ))}
          </div>
          <div className="opline">
            {[0, 15, 30, 45, 59].map((i) => (
              <span key={i}>{clock(points[i])}</span>
            ))}
          </div>
          <Capacity points={points}/>
        </section>
      )}
      {d.nodes.length > 0 && path !== "/cache" && (
        <section>
          <div className="opline">
            <h2>入口与网关</h2>
            <Link to="/nodes">集群详情 →</Link>
          </div>
          <div className="gatewayMap">
            <b>
              统一入口
              <br />
              nexus-chat
            </b>
            {d.nodes.map((n: Row) => (
              <div key={n.node}>
                <Tag color={n.online ? "green" : "red"}>
                  {n.online ? "在线" : "离线"}
                </Tag>
                网关 {n.node} · v{n.version}
                <p>
                  在线进程 {n.workers}　队列 {n.queued}　待上报 {n.backlog}
                </p>
                <div className="heat">{pointsAsLoad(d.patterns, n.node)}</div>
              </div>
            ))}
          </div>
          <small>
            色带按过去 24 小时项目请求量占比绘制。节点共享队列，积压量无需相加。
          </small>
        </section>
      )}
      {path === "/nodes" && (
        <section>
          <h2>批次调度</h2>
          {grid(
            d.lanes,
            "priority batches waiting running failed uncertain age",
          )}
        </section>
      )}
      {path !== "/" && (
        <section>
          <h2>网关与缓存来源 · 24 小时</h2>
          {grid(d.patterns, "node source calls errors ms saved")}
        </section>
      )}
    </>
  );
}
function pointsAsLoad(rows: Row[], node: string) {
  const total = rows.reduce((s, r) => s + r.calls, 0);
  return rows
    .filter((r) => r.node === node)
    .map((r, i) => (
      <i
        key={r.source}
        title={r.source + " · " + r.calls}
        style={{
          width: (100 * r.calls) / total + "%",
          background: ["#1961c5", "#0a9080", "#7c66ba", "#eb9944"][i % 4],
        }}
      />
    ));
}
function Quality({ d, path }: { d: Row; path: string }) {
  const report = JSON.parse(d.result);
  const rows: Row[] = report.rows || [];
  const [gap, change] = useState(2),
    [a, first] = useState(0),
    [b, second] = useState(1);
  const prompts: Row[] = d.prompts || [];
  if (path === "/prompts")
    return (
      <section>
        <h2>提示词对照</h2>
        <div className="pairs">
          {[a, b].map((x, i) => (
            <div key={i}>
              <Select
                aria-label={i ? "版本 B" : "版本 A"}
                value={prompts[x]?.version}
                onChange={(v) =>
                  (i ? second : first)(
                    prompts.findIndex((p) => p.version === v),
                  )
                }
                options={prompts.map((p) => ({
                  value: p.version,
                  label: "v" + p.version,
                }))}
                placeholder="选择版本"
              />
              <pre>
                {prompts[x]?.body.split("\n").map((line: string, j: number) => (
                  <div
                    key={j}
                    style={{
                      background:
                        line === prompts[i ? a : b]?.body.split("\n")[j]
                          ? "transparent"
                          : i
                            ? "#def5eb"
                            : "#ffeadf",
                    }}
                  >
                    {line}
                  </div>
                ))}
              </pre>
            </div>
          ))}
        </div>
        <p>着色表示同一行内容不同。以下为实际分流记录，费用为已计价部分。</p>
        {grid(d.versions, "prompt model calls errors ms usd")}
      </section>
    );
  if (!rows.length) return <Alert message="该项目尚无万题评测报告" />;
  const full = rows.filter((r) => r.model === "gpt-4.1");
  const replay = full.map((x) => {
    const y = rows.find(
      (r) => r.model === "gpt-4.1-mini" && r.category === x.category,
    );
    if (!y || !x.total || x.total !== y.total || y.usd == null || x.usd == null || y.usd >= x.usd) return x;
    return (100 * (x.correct - y.correct)) / x.total <= gap &&
      y.failed === 0 &&
      y.priced * 20 === y.total
      ? y
      : x;
  });
  const sum = (list: Row[], key: string) =>
    list.reduce((s, r) => s + r[key], 0);
  return (
    <section>
      <h2>
        万题实测 · OpenAI · {report.suite === "field" ? "独立挑战集" : "基础集"}
      </h2>
      {report.suite === "field" && (
        <p>
          包含 1,000
          条内部去标识推理记录。语义集沿用旧版，分数不与基础集直接比较。
        </p>
      )}
      <p>
        9,000 道生成题，每包 20 题。失败和格式错误均计错。另有{" "}
        {report.cache.total} 对语义样本，命中 {report.cache.hits} / 500，误命中{" "}
        {report.cache.falseHits} / 500。
      </p>
      <div className="pairs">
        {[full, rows.filter((r) => !full.includes(r))].map((list) => (
          <div key={list[0].model}>
            <b>
              {list[0].model}　{(100*sum(list, "correct") / sum(list,"total")).toFixed(2)}%
            </b>
            <p>
              {sum(list, "correct")} 题正确 · 已估 {money(sum(list, "usd"))} ·{" "}
              {sum(list,"total")/20 - sum(list, "priced")} 包待核
            </p>
            {list.map((r) => (
              <div className="rank" key={r.category}>
                <span>{r.category}</span>
                <meter max={r.total} value={r.correct} />
                <span>{((100 * r.correct) / r.total).toFixed(1)}%</span>
              </div>
            ))}
          </div>
        ))}
      </div>
      {path === "/routing" ? (
        <>
          <h3>按题型回放</h3>
          <label>
            允许准确率降低 {gap} 个百分点　
            <input
              type="range"
              min="0"
              max="15"
              value={gap}
              onChange={(e) => change(+e.target.value)}
            />
          </label>
          <p>
            回放正确率 {(100*sum(replay, "correct") / sum(replay,"total")).toFixed(2)}% · 已估{" "}
            {money(sum(replay, "usd"))}。仅在 mini
            费用更低、全部计价且无请求失败时允许切换。调整仅影响本页。
          </p>
          {grid(replay, "category model correct total p95 usd")}
          <h3>线上决策 · 24 小时</h3>
          {grid(d.routes, "category model proposed reason calls errors ms usd")}
        </>
      ) : (
        <details>
          <summary>查看题型明细与题库指纹</summary>
          <p>{report.digest}</p>
          {grid(
            rows,
            "category model total correct invalid failed p95 priced usd",
          )}
        </details>
      )}
    </section>
  );
}
export default function Operations({
  path,
  auth,
  base,
  restricted = false,
  admin = false,
}: {
  path: string;
  auth: string;
  base: string;
  restricted?: boolean;
  admin?: boolean;
}) {
  const [selected, openLines] = useState("");
  const [period, selectPeriod] = useState("day");
  const area = ["/", "/nodes", "/cache"].includes(path)
    ? "live"
    : ["/benchmark", "/routing", "/prompts"].includes(path)
      ? "quality"
      : path.slice(1);
  const [edit, set] = useState<Row>(),
    [busy, lock] = useState(false);
  const { message } = App.useApp();
  const headers = { Authorization: auth, "X-Nexus": "console" };
  const get = async (url: string, signal: AbortSignal) =>
    (await axios.get(base + url, { headers, signal, timeout: 6000 })).data;
  const q = useQuery<Row>({
    queryKey: ["ops", base, path],
    refetchInterval: area === "live" ? 5000 : 30000,
    queryFn: async ({ signal }) => {
      const data = await get("/ops/" + area, signal);
      if (admin&&base.endsWith("/1")&&["/billing","/benchmark"].includes(path)) data.lab=await get("/ops/lab",signal)
      if (admin&&path==="/access") data.deployment=await get("/ops/live",signal)
      if (area === "incidents") data.alerts = await get("/alerts?runtime=true", signal);
      if (path === "/prompts")
        data.prompts = (await get("/platform", signal)).prompts;
      return data;
    },
  });
  async function send(target:string,body:Row){
    lock(true);
    try{
     await axios.post(base+"/ops/"+target,body,{headers,timeout:8000})
     message.success("操作已记录")
     return true
    }catch{message.error("操作未确认，请检查输入、任务状态及权限");return false}
    finally{await q.refetch();lock(false)}
  }
  async function review(body: Row) {
    lock(true);
    try {
      await axios.post(
        base + "/ops/review/" + body.kind + "/" + body.id,
        body,
        { headers, timeout: 6000 },
      );
      message.success("已记录审核结果");
      return true;
    } catch {
      message.error("未确认写入，请刷新后核对状态和凭据");
      return false;
    } finally {
      await q.refetch();
      lock(false);
    }
  }
  async function save(body: Row) {
    lock(true);
    try {
      const owner = area === "access";
      await axios.post(
        base +
          "/ops/" +
          (owner
            ? "owner/" + body.id
            : path === "/cache"
              ? "reject/" + body.id
              : "incident"),
        owner
          ? {
              version: body.version,
              person: body.principal,
              team: body.department,
            }
          : body,
        { headers, timeout: 6000 },
      );
      set(undefined);
      message.success("已记录");
    } catch {
      message.error("未确认写入，请核对权限、最新状态和输入");
    } finally {
      await q.refetch();
      lock(false);
    }
  }
  const d = q.data;
  if (q.isError)
    return (
      <Alert
        type="warning"
        message="运营数据读取失败"
        action={<Button onClick={() => q.refetch()}>重试</Button>}
      />
    );
  if (!d) return <Spin />;
  const periods: Row[] = (d.periods || [])
    .filter((r: Row) => r.span === period)
    .map((r: Row) => ({ ...r, invoice: r.usd }));
  const closed = d.incidents?.filter((r: Row) => r.seconds != null) || [];
  const anomalies = d.daily?.filter(
    (r: Row, i: number) =>
      i < 24 && r.baseline > 0 && r.amount > 2 * r.baseline,
  );
  return (
    <div className="operations" data-area={area}>
      <Workbench path={path} d={d} busy={busy} send={send}/>
      {area === "live" && <Pulse d={d} path={path} />}
      {path === "/cache" && d.savings && (
        <section>
          <h2>缓存收益与复核</h2>
          <p>
            UTC 今日 · 节省 {money(d.savings.gross)} · 全项目嵌入成本{" "}
            {money(d.savings.embedding)} · 扣除全部嵌入后的净额{" "}
            {d.savings.unresolved === 0
              ? money(d.savings.gross - d.savings.embedding)
              : "待同步或待核"}
          </p>
          <p>
            分项计量启用后 · 缓存专用嵌入 {money(d.savings.cache_cost)} ·
            已计价净节省{" "}
            {d.savings.unknown_embeddings
              ? "待核"
              : money(d.savings.tracked - d.savings.cache_cost)}{" "}
            · 污染拦截 {d.savings.blocked} 次
          </p>
          <h3>相似问法聚类 · 近 7 天</h3>
          {grid(
            d.clusters || [],
            "cluster_id cache_task variants calls hits similarity threshold blocked",
          )}
          <p>嵌入包括会话摘要，约每分钟同步一次。下表为最近 50 次向量命中。</p>
          {grid(
            d.matches,
            "created model topic_hash similarity threshold rejected_by",
            admin
              ? (r) =>
                  !r.rejected_by && (
                    <Popconfirm
                      title="标记误命中并使本项目已有缓存全部失效？"
                      onConfirm={() => save({ id: r.id })}
                    >
                      <Button disabled={busy}>标记误命中</Button>
                    </Popconfirm>
                  )
              : undefined,
          )}
        </section>
      )}
      {path === "/benchmark" && admin && (
        <Ballots rows={d.review || []} submit={review} busy={busy} />
      )}
      {path==="/benchmark" && d.experiments && <section>
        <h2>质量门禁趋势</h2>
        <p>仅比较题库指纹一致的批次。空值表示未取得分数。</p>
        {grid(d.experiments.map((r:Row)=>({...r,fingerprint:r.fingerprint?.slice(0,12)})),"run_no created fingerprint total full_hits mini_hits auto_hits reason")}
      </section>}
      {area === "quality" && <Quality d={d} path={path} />}
      {area === "billing" && (
        <>
          <section>
            <h2>账单核对 · UTC</h2>
            <p>估算和供应商账单按日、模型及用途匹配。未导入的账单保留为空。</p>
            {anomalies.length > 0 && (
              <Alert
                type="warning"
                message={
                  "已估费用超过前七日均值两倍 · " +
                  anomalies
                    .map((r: Row) => String(r.billed).slice(0, 10))
                    .join("、")
                }
              />
            )}
            <p>
              按完整周期合计已知金额。周报从周一开始，资料不全时不计算差额。
              <Select
                aria-label="报表周期"
                value={period}
                onChange={(v) => {
                  selectPeriod(v);
                  openLines("");
                }}
                options={[
                  { value: "day", label: "日报" },
                  { value: "week", label: "周报" },
                  { value: "month", label: "月报" },
                ]}
              />
            </p>
            {d.periods ? (
              <div key={period} className="periods">
                {grid(
                  periods,
                  "billed lines estimate invoice delta incomplete differences unresolved missing_invoice missing_estimate",
                  (r) => (
                    <Button size="small" onClick={() => openLines(r.billed)}>
                      查看明细
                    </Button>
                  ),
                )}
              </div>
            ) : (
              <Alert type="warning" message="当前服务尚未提供完整周期汇总" />
            )}
            {selected && (
              <BillingLines
                key={period + selected}
                base={base}
                auth={auth}
                span={period}
                start={selected}
                close={() => openLines("")}
              />
            )}
            <details>
              <summary>最近 200 条账单明细</summary>
              {grid(
                d.invoices.map((r: Row) => ({ ...r, invoice: r.usd })),
                "billed model kind estimate invoice delta unresolved status",
              )}
            </details>
          </section>
          <section>
            <h2>待核费用 · 最近 200 条</h2>
            <p>
              仅允许审批已结束账期内单笔可核实的差额，其他情况继续保留冻结。
            </p>
            {grid(
              d.pending,
              "started model outcome pending open_count upstream_status check_reason id",
              restricted
                ? undefined
                : (r) => (
                    <Space>
                      <Link to={"/usage?trace=" + r.id}>定位请求</Link>
                      <Charge key={r.id} r={r} busy={busy} submit={review} />
                    </Space>
                  ),
            )}
          </section>
          <section>
            <div className="opline">
              <h2>费用归属 · 30 天</h2>
              {!restricted && <Link to="/access">管理归属 →</Link>}
            </div>
            {grid(
              d.costs,
              "department principal client_tag label key_id model calls amount unit_cost pending unresolved",
            )}
          </section>
          <section>
            <h2>审批记录</h2>
            {grid(d.accepted || [], "approved actor id usd note")}
          </section>
          <Advice d={d} />
          <section>
            <h2>Token 异常 · 近 30 天</h2>
            <p>
              同模型前 100 次用量至少有 20
              条，且本次超过均值两倍和均值加三倍标准差。最多显示最近 50 条。
            </p>
            {grid(
              d.anomalies || [],
              "created model tokens usual id",
              restricted
                ? undefined
                : (r) => <Link to={"/usage?trace=" + r.id}>查看请求</Link>,
            )}
          </section>
          <section>
            <h2>每日费用</h2>
            <p>每次成功成本按分组总费用除以成功次数计算。存在待核或没有成功请求时留空。</p>
            {grid(d.daily, "billed amount baseline unresolved")}
          </section>
        </>
      )}
      {area === "access" && (
        <>
          <section>
            <h2>密钥归属</h2>
            <p>
              归属用于费用统计。变更会影响历史费用分组，保持原有项目访问权限。
            </p>
            {grid(
              d.owners,
              "label id revoked department principal version",
              (r) => (
                <Button onClick={() => set(r)}>分配</Button>
              ),
            )}
          </section>
          <section>
            <h2>操作审计 · 最近 100 条</h2>
            {grid(d.history, "version created actor action target")}
          </section>
        </>
      )}
      {area === "incidents" && (
        <>
          {d.diagnostics && <Diagnostics rows={d.diagnostics}/>}
          <section>
            <h2>当前告警</h2>
            <p>监控规则覆盖本机集群。认领记录归属当前项目。</p>
            {d.alerts
              .filter((a: Row) => a.state !== "inactive")
              .map((a: Row) => (
                <div key={a.name} className="opline">
                  {a.summary}
                  <Button
                    disabled={
                      busy ||
                      d.incidents.some(
                        (r: Row) => r.stage === "ACK" && r.rule === a.name,
                      )
                    }
                    onClick={() =>
                      save({ rule: a.name, id: crypto.randomUUID() })
                    }
                  >
                    认领
                  </Button>
                </div>
              ))}
            {d.alerts.every((a: Row) => a.state === "inactive") && (
              <Tag color="green">暂无活动告警</Tag>
            )}
          </section>
          <section>
            <h2>事件记录</h2>
            <p>
              最近 {closed.length} 条已关闭事件从认领到关闭平均耗时{" "}
              {closed.length
                ? Math.round(
                    closed.reduce((s: number, r: Row) => s + r.seconds, 0) /
                      closed.length,
                  ) + " 秒"
                : "—"}
            </p>
            {grid(
              d.incidents,
              "rule actor stage opened seconds resolution",
              (r) =>
                r.stage === "ACK" && (
                  <Button onClick={() => set({ id: r.id, resolution: "" })}>
                    关闭事件
                  </Button>
                ),
            )}
          </section>
          <section>
            <h2>异常批次</h2>
            <p>出站结果未知时禁止自动重试，请先核对账本。</p>
            {grid(d.dead, "id failed uncertain")}
          </section>
        </>
      )}
      <Modal
        title={area === "access" ? "分配费用归属" : "关闭事件"}
        open={!!edit}
        confirmLoading={busy}
        onCancel={() => set(undefined)}
        onOk={() => edit && save(edit)}
        okButtonProps={{
          disabled:
            area === "access"
              ? !(edit?.principal?.trim() && edit?.department?.trim())
              : !edit?.resolution?.trim(),
        }}
      >
        {area === "access" ? (
          <Space direction="vertical">
            <Input
              placeholder="部门"
              maxLength={60}
              value={edit?.department || ""}
              onChange={(e) => set({ ...edit, department: e.target.value })}
            />
            <Input
              placeholder="负责人"
              maxLength={60}
              value={edit?.principal || ""}
              onChange={(e) => set({ ...edit, principal: e.target.value })}
            />
          </Space>
        ) : (
          <Input.TextArea
            placeholder="处理记录"
            maxLength={300}
            value={edit?.resolution}
            onChange={(e) => set({ ...edit, resolution: e.target.value })}
          />
        )}
      </Modal>
    </div>
  );
}

function BillingLines({
  base,
  auth,
  span,
  start,
  close,
}: {
  base: string;
  auth: string;
  span: string;
  start: string;
  close: () => void;
}) {
  const [filter, change] = useState("ALL");
  const [page, go] = useState(1);
  const q = useQuery<{ rows: Row[]; more: boolean }>({
    queryKey: ["billing-lines", base, span, start, filter, page],
    queryFn: async ({ signal }) =>
      (
        await axios.get(base + "/ops/billing/lines", {
          signal,
          headers: { Authorization: auth, "X-Nexus": "console" },
          params: { span, start, filter, page },
          timeout: 6000,
        })
      ).data,
  });
  return (
    <Modal
      open
      width={960}
      title={
        start +
        " 起 · " +
        { day: "日报", week: "周报", month: "月报" }[span] +
        "明细"
      }
      onCancel={close}
      footer={null}
    >
      <p>仅展示已知金额。缺账单、缺估算或存在待核用量的明细均归为资料不全。</p>
      <Space wrap>
        <Select
          aria-label="对账状态"
          style={{ width: 150 }}
          value={filter}
          onChange={(v) => {
            change(v);
            go(1);
          }}
          options={[
            { value: "ALL", label: "全部明细" },
            { value: "EXCEPTION", label: "仅异常" },
            { value: "INCOMPLETE", label: "资料不全" },
            { value: "DIFFERENCE", label: "金额不符" },
          ]}
        />
        <Button
          disabled={page <= 1 || q.isFetching}
          onClick={() => go(page - 1)}
        >
          上一页
        </Button>
        第 {page} 页
        <Button
          disabled={!q.data?.more || q.isFetching}
          onClick={() => go(page + 1)}
        >
          下一页
        </Button>
      </Space>
      {q.isError ? (
        <Alert
          message="明细读取失败"
          action={<Button onClick={() => q.refetch()}>重试</Button>}
        />
      ) : q.data ? (
        grid(
          q.data.rows.map((r) => ({ ...r, invoice: r.usd })),
          "billed model kind estimate invoice delta unresolved status",
        )
      ) : (
        <Spin />
      )}
    </Modal>
  );
}
