import { Quality } from "./Quality";
import { Review } from "./Review";
import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Alert,
  App,
  Button,
  Form,
  Input,
  InputNumber,
  Select,
  Spin,
  Switch,
  Table,
  Tag,
} from "antd";
import {
  Network,
  Route,
  Database,
  FlaskConical,
  BadgeDollarSign,
  BookOpen,
} from "lucide-react";
import axios from "axios";
export const platformTabs = [
  ["/nodes", "网关集群", Network],
  ["/benchmark", "基准评测", FlaskConical],
  ["/routing", "路由决策", Route],
  ["/cache", "语义缓存", Database],
  ["/budgets", "预算治理", BadgeDollarSign],
  ["/prompts", "提示词版本", BookOpen],
] as const;
type Row = Record<string, any>;
type Snapshot = {
  admin: boolean;
  policy: Row;
  budget: Row;
  nodes: Row[];
  scores: Row[];
  datasets: Row[];
  keys: Row[];
  sources: Row[];
  prompts: Row[];
  decisions: Row[];
};
const money = (n: number) => (n == null ? "—" : "$" + Number(n).toFixed(7));
const date = (s: string) =>
  new Date(s).toLocaleString("zh-CN", {
    timeZone: "Asia/Shanghai",
    hour12: false,
  });
const sources: Record<string, string> = {
  rejected: "请求失败",
  generation: "生成路径",
  memory: "本地内存",
  redis: "Redis",
  merged: "并发合并",
  pgvector: "向量检索",
};
const reasons: Record<string, string> = {
  prefer_quality:"优先质量", prefer_latency:"优先延迟", pressure:"候选拥塞", price:"费用保护",
  baseline_unscored:"题型未覆盖，保留强模型", quality: "正确率优先",
  complex: "复杂任务",
  economy: "成本优先",
  fixed: "固定版本",
  latency: "延迟保护",
  unpriced: "缺少定价",
  no_evidence: "无完整评测",
  unsupported_pair: "模型未配对评测",
};
export function why(s: string) {
  return (
    (s.startsWith("shadow_") ? "观察 · " : "") +
    (reasons[s.replace(/^shadow_/, "")] || s)
  );
}
function grid(
  items: Row[],
  key: string,
  fields: [string, string, ((v: any, r: Row) => React.ReactNode)?][],
  limit = 10,
) {
  return (
    <Table
      size="small"
      rowKey={key}
      dataSource={items}
      scroll={{ x: "max-content" }}
      pagination={
        items.length > limit
          ? { pageSize: limit, showSizeChanger: false }
          : false
      }
      columns={fields.map(([title, dataIndex, render]) => ({
        title,
        dataIndex,
        render: render || ((v: any) => v ?? "—"),
      }))}
    />
  );
}
type Props = { base: string; auth: string; path: string; version: number };
export function Platform({ base, auth, path, version }: Props) {
  const url = base + "/platform",
    headers = { Authorization: auth, "X-Nexus": "console" };
  const { message } = App.useApp();
  const [busy, setBusy] = useState(false);
  const [form] = Form.useForm();
  const [run, setRun] = useState(""),
    [category, setCategory] = useState("Java"),
    [page, setPage] = useState(1);
  const q = useQuery({
    queryKey: ["platform", base],
    queryFn: async ({ signal }) =>
      (await axios.get<Snapshot>(url, { headers, signal, timeout: 6000 })).data,
    refetchInterval: 5000,
  });
  const id = run || q.data?.datasets[0]?.id;
  const cases = useQuery({
    queryKey: ["samples", base, id, category, page],
    enabled: path === "/benchmark" && !!id,
    queryFn: async ({ signal }) =>
      (
        await axios.get<Row[]>(url + "/cases", {
          headers,
          signal,
          params: { run: id, category, page },
        })
      ).data,
  });
  async function save(action: string, body: Row) {
    setBusy(true);
    try {
      await axios.post(url + "/" + action, body, { headers, timeout: 8000 });
      message.success("已保存，网关将在下一轮同步");
      if (action === "prompt") form.resetFields();
    } catch (e) {
      message.error(
        axios.isAxiosError(e) && e.response?.status === 409
          ? "版本冲突或灰度尚未结束，请核对最新配置"
          : "保存失败，请检查参数与权限",
      );
    } finally {
      await q.refetch();
      setBusy(false);
    }
  }
  if (!q.data)
    return q.isError ? (
      <Alert
        type="error"
        message="读取平台数据失败"
        action={<Button onClick={() => q.refetch()}>重试</Button>}
      />
    ) : (
      <Spin />
    );
  const {
    policy: p,
    nodes,
    decisions,
    keys,
    budget: b,
    prompts,
    scores,
    datasets,
    sources: counts,
    admin,
  } = q.data;
  const selected = datasets.find((x) => x.id === id),
    rows = scores.filter((x) => x.id === id);
  const total = counts.reduce((a, x) => a + x.calls, 0),
    hits = counts.reduce(
      (a, x) =>
        a + (["generation", "rejected"].includes(x.source) ? 0 : x.calls),
      0,
    );
  const latest = prompts[0]?.version || 0;
  const pct = b.daily_usd
    ? (100 * (b.settled_usd + b.pending_usd)) / b.daily_usd
    : 0;
  const elapsed = Date.now() % 86400000;
  return (
    <div className="platform">
      {q.isError && (
        <Alert type="warning" message="刷新失败，以下是上次成功的快照" />
      )}
      {path === "/nodes" && admin && (
        <>
          <h2>
            推理入口 · {nodes.filter((n) => n.online).length} / {nodes.length}{" "}
            在线
          </h2>
          <p>
            目标配置 v{version}，心跳超过 7
            秒视为离线。工作节点按集群去重，各行不可相加。
          </p>
          {grid(nodes, "node", [
            ["网关", "node"],
            [
              "状态",
              "online",
              (v, r) => (
                <Tag
                  color={
                    !v ? "red" : r.version === version ? "green" : "orange"
                  }
                >
                  {!v ? "离线" : r.version === version ? "已同步" : "同步中"}
                </Tag>
              ),
            ],
            ["配置", "version"],
            ["工作节点", "workers"],
            ["待处理", "queued"],
            ["待上报", "backlog"],
            ["最近心跳 · 北京时间", "seen", date],
          ])}
        </>
      )}
      {path === "/benchmark" && admin && base.endsWith("/1") && (
        <>
          <Quality />
          <Review />
        </>
      )}
      {path === "/benchmark" &&
        (!selected ? (
          <Alert message="本项目暂无已核验的评测" />
        ) : (
          <>
            <h2>OpenAI 实测 · {selected.total} 个样本</h2>
            <Select
              aria-label="评测批次"
              value={id}
              options={datasets.map((d) => ({
                value: d.id,
                label: date(d.created),
              }))}
              onChange={(v) => {
                setRun(v);
                setPage(1);
              }}
            />
            <p>
              每款模型 1,200 题，每 10 题一次调用。费用按用量估算，P95
              按调用统计。另测 500 对缓存样本，正例命中 {selected.hits}
              /250，负例误收 {selected.mistakes}/250。
            </p>
            {grid(
              rows.map((x) => ({ ...x, k: x.category + x.model })),
              "k",
              [
                ["类别", "category"],
                ["模型", "model"],
                ["正确数", "correct", (v, r) => v + " / " + r.total],
                [
                  "正确率",
                  "total",
                  (v, r) => ((100 * r.correct) / v).toFixed(1) + "%",
                ],
                ["费用", "usd", money],
                ["P95 (ms)", "p95"],
                ["已计价组", "priced"],
                ["格式错误", "invalid"],
              ],
              20,
            )}
            <h2>逐题复核</h2>
            <Select
              aria-label="题目类别"
              value={category}
              options={[
                ...new Set([...rows.map((x) => x.category), "语义缓存"]),
              ].map((value) => ({ value }))}
              onChange={(v) => {
                setPage(1);
                setCategory(v);
              }}
            />
            {cases.isError ? (
              <Alert type="error" message="题目读取失败" />
            ) : (
              <Table
                size="small"
                rowKey="sample"
                loading={cases.isFetching}
                dataSource={cases.data}
                scroll={{ x: 720 }}
                pagination={{
                  current: page,
                  pageSize: 20,
                  total:
                    category === "语义缓存"
                      ? 500
                      : rows.find((x) => x.category === category)?.total,
                  onChange: setPage,
                  showSizeChanger: false,
                }}
                columns={[
                  { title: "编号", dataIndex: "sample", width: 72 },
                  { title: "题目", dataIndex: "question" },
                  {
                    title: "预期",
                    dataIndex: "expected",
                    width: 90,
                    render: (v) =>
                      category === "语义缓存"
                        ? v === "1"
                          ? "命中"
                          : "拒绝"
                        : v,
                  },
                  {
                    title: "判定",
                    width: 245,
                    render: (_, r) =>
                      r.pair
                        ? (JSON.parse(r.pair).accepted ? "命中" : "拒绝") +
                          " · " +
                          JSON.parse(r.pair).sim.toFixed(4)
                        : Object.entries(JSON.parse(r.scores)).map(
                            ([m, ok]) => (
                              <Tag key={m} color={ok ? "green" : "red"}>
                                {m} {ok ? "对" : "错"}
                              </Tag>
                            ),
                          ),
                  },
                ]}
              />
            )}
          </>
        ))}
      {path === "/routing" && (
        <>
          <h2>
            路由策略 v{p.version} · {p.shadow ? "仅观察" : "已启用灰度决策"}
          </h2>
          <Alert
            type={p.ready ? "info" : "warning"}
            message={
              p.ready
                ? "评测批次 " +
                  p.run.slice(0, 8) +
                  " · 8 类配对及计费完整。新批次导入后自动回到仅观察。"
                : "评测缺失、格式错误或未完整计费。当前无法启用自动换模。"
            }
          />
          <p>
            仅对智能路由生效。超过正确率差值优先选择
            GPT-4.1。实际切换需要已批准的双版本灰度。缓存阈值受校准下限保护。
          </p>
          <Form
            layout="inline"
            key={p.version + ":" + p.run + ":" + p.ready}
            initialValues={p}
            disabled={!admin || busy || q.isError}
            onFinish={(v) =>
              save("policy", { ...v, version: p.version, run: p.run })
            }
          >
            {(
              [
                ["gap", "正确率差（百分点）", 0, 20],
                ["cutoff", "向量阈值", 0.75, 1],
                ["warning", "预算预警（%）", 1, 100],
              ] as const
            ).map(([name, label, min, max]) => (
              <Form.Item
                key={name}
                name={name}
                label={label}
                rules={[{ required: true }]}
              >
                <InputNumber
                  min={min}
                  max={max}
                  precision={min === 0.75 ? 4 : 0}
                  step={min === 0.75 ? 0.001 : 1}
                />
              </Form.Item>
            ))}
            <Form.Item label="仅观察" name="shadow" valuePropName="checked">
              <Switch disabled={!admin || busy || q.isError || !p.ready} />
            </Form.Item>
            {admin && (
              <Button type="primary" htmlType="submit">
                保存策略
              </Button>
            )}
          </Form>
          <h2>最近 100 次决策</h2>
          {grid(decisions, "id", [
            ["时间", "created", date],
            ["类别", "category"],
            ["推荐", "proposed"],
            ["实际路由", "model"],
            ["依据", "reason", why],
            ["网关", "node"],
            ["策略", "policy"],
            ["评测批次", "evidence_run", (v) => v?.slice(0, 8) ?? "—"],
            ["提示词", "prompt"],
            ["状态", "status"],
            ["耗时 (ms)", "duration"],
            ["首字 (ms)", "first_ms"],
            ["每 Token (ms)", "token_ms"],
            ["生成费用", "estimated_usd", money],
            [
              "追踪",
              "id",
              (v, r) =>
                r.outcome ? (
                  <Link to={"/usage?trace=" + v}>请求详情</Link>
                ) : (
                  <code>{v}</code>
                ),
            ],
          ])}
        </>
      )}
      {path === "/cache" && (
        <>
          <h2>
            近 24 小时 · 命中 {hits} / {total}
          </h2>
          <p>
            向量阈值 {p.cutoff}
            ，同时检查主题。分母包含关闭缓存、失败和未命中的请求。节省为估算的生成费用，未扣嵌入费用。
          </p>
          {grid(counts, "source", [
            ["来源", "source", (v) => sources[v] || v],
            ["次数", "calls"],
            ["节省", "saved", money],
            ["P95 (ms)", "p95"],
          ])}
          <h2>最近决策中的缓存命中</h2>
          {grid(
            decisions.filter(
              (x) => !["generation", "rejected"].includes(x.source),
            ),
            "id",
            [
              ["北京时间", "created", date],
              ["来源", "source", (v) => sources[v] || v],
              ["网关", "node"],
              ["模型", "model"],
              ["节省", "saved", (v) => money(v / 1e9)],
              [
                "追踪",
                "id",
                (v, r) =>
                  r.outcome ? (
                    <Link to={"/usage?trace=" + v}>请求详情</Link>
                  ) : (
                    <code>{v}</code>
                  ),
              ],
            ],
          )}
        </>
      )}
      {path === "/budgets" && (
        <>
          <h2>今日生成预算 · UTC 日</h2>
          <Alert
            type={pct >= p.warning ? "warning" : "info"}
            message={
              "已用 " +
              money(b.settled_usd) +
              "　待结算 " +
              money(b.pending_usd) +
              "　上限 " +
              money(b.daily_usd) +
              "　占用 " +
              pct.toFixed(1) +
              "%"
            }
          />
          <p>
            预警线 {p.warning}%。按今日已用金额线性外推全天约{" "}
            {elapsed > 60000
              ? money((b.settled_usd * 86400000) / elapsed)
              : "样本不足"}
            。<Link to="/fleet">调整项目限额</Link>
          </p>
          {admin && (
            <>
              <h2>密钥日限额</h2>
              <p>0 表示仅受项目限制。展示有效或当日有用量的前 100 把密钥。</p>
              {grid(keys, "id", [
                ["名称", "label"],
                ["标识", "id", (v) => v.slice(0, 8)],
                ["已用", "spent", money],
                ["待结算", "pending", money],
                [
                  "日限额 (USD)",
                  "cap_usd",
                  (v, r) =>
                    r.active ? (
                      <Form
                        layout="inline"
                        key={r.id + ":" + v}
                        initialValues={{ amount: v }}
                        onFinish={(x) =>
                          save("cap", { ...x, id: r.id, previous: v })
                        }
                      >
                        <Form.Item name="amount" rules={[{ required: true }]}>
                          <InputNumber
                            style={{ width: 145 }}
                            min={0}
                            max={99999.9999999}
                            precision={7}
                          />
                        </Form.Item>
                        <Button disabled={busy || q.isError} htmlType="submit">
                          更新
                        </Button>
                      </Form>
                    ) : (
                      "已失效"
                    ),
                ],
              ])}
            </>
          )}
        </>
      )}
      {path === "/prompts" && admin && (
        <>
          <h2>发布系统提示词</h2>
          <p>
            仅在调试时勾选或请求携带 X-Nexus-Prompt: active
            时生效。按密钥分流，灰度期间须先全量发布才能再次灰度。回滚时载入旧版，按
            100% 重发。
          </p>
          <Form
            form={form}
            key={latest}
            initialValues={{ percent: 100 }}
            onFinish={(v) => save("prompt", { ...v, version: latest })}
          >
            <Form.Item
              name="body"
              rules={[{ required: true, whitespace: true }]}
            >
              <Input.TextArea
                rows={4}
                showCount
                maxLength={1200}
                placeholder="输入系统提示词"
              />
            </Form.Item>
            <Form.Item
              label="发布比例（%）"
              name="percent"
              rules={[{ required: true }]}
            >
              <InputNumber
                precision={0}
                min={prompts[0]?.percent === 100 ? 1 : 100}
                max={100}
              />
            </Form.Item>
            <Button
              type="primary"
              htmlType="submit"
              disabled={busy || q.isError}
            >
              发布 v{latest + 1}
            </Button>
          </Form>
          <h2>最近 30 个版本</h2>
          {grid(prompts, "version", [
            ["版本", "version"],
            [
              "正文",
              "body",
              (v) => (
                <div
                  style={{
                    maxWidth: 460,
                    whiteSpace: "pre-wrap",
                    overflowWrap: "anywhere",
                  }}
                >
                  {v}
                </div>
              ),
            ],
            ["比例", "percent", (v) => v + "%"],
            ["发布时间", "created", date],
            [
              "操作",
              "load",
              (_, r) => (
                <Button
                  onClick={() =>
                    form.setFieldsValue({ body: r.body, percent: 100 })
                  }
                >
                  载入旧版
                </Button>
              ),
            ],
          ])}
        </>
      )}
    </div>
  );
}
