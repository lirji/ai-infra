import { useState } from "react";
import {
  App,
  Alert,
  Button,
  Form,
  InputNumber,
  Modal,
  Select,
  Spin,
  Switch,
  Table,
  Tag,
} from "antd";
import { useQuery } from "@tanstack/react-query";
import axios from "axios";
import { Play, SlidersHorizontal } from "lucide-react";
import css from "./fleet.module.css";

type Rule = {
  strategy: string;
  a: number;
  b: number;
  c: number;
  parallel: number;
  strict: boolean;
  rpm: number;
  tpm: number;
  generation: number;
  tokens: number;
  reservations: number;
  unresolved: number;
  daily_usd: number;
  settled_usd: number;
  pending_usd: number;
  pending_calls: number;
};
type Node = { circuit: string; latency_ms: number; failures: number; id: number; healthy: boolean; active: number; calls: number };
type Sample = { node: number; ms: number; ok: boolean };
type Report = {
  strategy: string;
  samples: Sample[];
  ok: number;
  rps: number;
  p50: number;
  p95: number;
  p99: number;
};
type Run = { id: string; actor: string; created: string; payload: string };
type Cluster = {
  context: string;
  namespace: string;
  phase: string;
  digest: string;
  revision: string;
  at: number;
  ready: number;
  target: number;
  active: number | null;
  generation: number;
  nodes: {
    node: string;
    ready: boolean;
    arch: string;
    gpu: number;
    zone: string | null;
  }[];
};
type Timing = {
  median_ms: number;
  relative_rmse?: number;
  weight_bytes?: number;
};
type Metal = {
  device: string;
  fp16: Timing;
  q8: Timing;
  q4: Timing;
  kv_bytes: number;
  local_decode: Timing;
  ipc_decode: Timing;
  plain: Timing;
  fused: Timing;
  rollback: Timing;
};
type Data = {
  metal?: Metal;
  nodes: Node[];
  runs: Run[];
  settings: Rule;
  admin: boolean;
  cluster?: Cluster;
};
const strategies: Record<string, string> = {
  round: "加权轮询",
  least: "最少在途",
  prefix: "前缀亲和",
  adaptive: "延迟自适应",
};
function summary(values: [string, string | number][]) {
  return (
    <section className="stats">
      {values.map(([label, value]) => (
        <div key={label}>
          <small>{label}</small>
          <strong>{value}</strong>
        </div>
      ))}
    </section>
  );
}
export function Fleet({
  live,
  path,
  auth,
  base,
}: {
  live: boolean;
  path: string;
  auth: string;
  base: string;
}) {
  const [draft, edit] = useState<Rule | null>(null);
  const [pending, wait] = useState(false);
  const [selected, select] = useState("");
  const { message } = App.useApp();
  const headers = { Authorization: auth, "X-Nexus": "console" };
  const q = useQuery({
    queryKey: ["fleet", base],
    queryFn: async ({ signal }) =>
      (
        await axios.get<Data>(base + "/fleet", {
          signal,
          headers,
          timeout: 6000,
        })
      ).data,
    refetchInterval: 5000,
  });
  async function submit(payload?: Rule) {
    wait(true);
    try {
      const response = await axios.post(
        base + (payload ? "/fleet" : "/lab"),
        payload || {},
        { headers, timeout: 8500 },
      );
      if (!payload) select(response.data.id);
      edit(null);
      await q.refetch();
      message.destroy();
      message.success(
        payload ? "规则已保存，请等待策略同步" : "已完成本地模拟实验",
      );
    } catch (err) {
      message.error(
        axios.isAxiosError(err) && err.response?.status === 409
          ? "版本已变化，请关闭后重新编辑"
          : "执行失败，请检查参数及网关状态",
      );
      await q.refetch();
    } finally {
      wait(false);
    }
  }
  if (q.isError)
    return (
      <Alert
        type="error"
        message="数据读取失败"
        action={<Button onClick={() => q.refetch()}>重试</Button>}
      />
    );
  if (!q.data) return <Spin />;
  const { settings: s, nodes, admin, runs, cluster: c, metal } = q.data;
  if (path === "/cluster") {
    if (!admin) return <Alert type="info" message="集群信息仅管理员可见" />;
    if (!c?.nodes)
      return (
        <Alert
          type="info"
          message="尚无集群快照。运行 scripts/nexus cluster 后刷新。"
        />
      );
    const stale = Date.now() / 1000 - c.at > 30;
    return (
      <>
        {stale && (
          <Alert
            type="warning"
            message="当前显示上次快照。启动 scripts/nexus watch 可连续刷新。"
          />
        )}
        {summary([
          ["就绪节点", c.nodes.filter((n) => n.ready).length],
          ["可分配 GPU 总量", c.nodes.reduce((a, n) => a + n.gpu, 0)],
          ["就绪 / 目标副本", c.ready + " / " + c.target],
          ["在途请求", c.active ?? "—"],
        ])}
        <section>
          <h2>
            {c.context} · {c.namespace}{" "}
            <Tag
              color={stale ? "default" : c.phase === "READY" ? "green" : "blue"}
            >
              {c.phase}
            </Tag>
          </h2>
          <p>
            独立 Kubernetes 模拟推理环境 · 更新于{" "}
            {new Date(c.at * 1000).toLocaleString("zh-CN", {
              timeZone: "Asia/Shanghai",
            })}
            （北京时间）
          </p>
          <Table
            rowKey="node"
            dataSource={c.nodes}
            pagination={false}
            scroll={{ x: 560 }}
            columns={[
              { title: "节点", dataIndex: "node" },
              {
                title: "状态",
                render: (_, r) => (r.ready ? "就绪" : "不可用"),
              },
              { title: "架构", dataIndex: "arch" },
              { title: "可用区", render: (_, r) => r.zone || "未标记" },
              { title: "GPU 总量", dataIndex: "gpu" },
            ]}
          />
          <footer>
            版本 {c.revision}　·　资源代次 {c.generation}
          </footer>
          <footer className={css.digest}>模拟引擎 SHA-256　{c.digest}</footer>
        </section>
      </>
    );
  }
  if(live && path==="/lab")return <Alert message="真实工作区不运行模拟副本实验"/>;
  if (path === "/lab") {
    const current = runs.find((x) => x.id === selected) || runs[0];
    const data = current
      ? (JSON.parse(current.payload) as {
          dataset: string;
          concurrency: number;
          results: Report[];
        })
      : null;
    return (
      <>
        <section>
          <h2>
            路由策略对比
            <Button
              type="primary"
              loading={pending}
              icon={<Play size={15} />}
              onClick={() => submit()}
            >
              运行实验
            </Button>
          </h2>
          <p>
            新实验为第三副本增加 40 ms 模拟延迟 · 每种策略 12 个非流式请求 · 并发 3 · 不消耗模型额度
          </p>
          {!data ? (
            <Alert message="运行实验后可查看各策略的分布与原始样本。" />
          ) : (
            <>
              <Select
                style={{ width: "100%", maxWidth: 370 }}
                aria-label="实验记录"
                value={current.id}
                onChange={select}
                options={runs.map((x) => ({
                  value: x.id,
                  label:
                    new Date(x.created).toLocaleString("zh-CN", {
                      timeZone: "Asia/Shanghai",
                    }) +
                    " · " +
                    x.actor +
                    " · " +
                    x.id.slice(0, 8),
                }))}
              />
              <footer>
                数据集 {data.dataset}　·　最近 12 次实验（北京时间）
              </footer>
              <Table
                rowKey="strategy"
                style={{ marginTop: 20 }}
                pagination={false}
                scroll={{ x: 700 }}
                dataSource={data.results}
                columns={[
                  {
                    title: "策略",
                    dataIndex: "strategy",
                    render: (k) => strategies[k],
                  },
                  {
                    title: "成功数",
                    render: (_, r) => r.ok + " / " + r.samples.length,
                  },
                  ...(["rps", "p50", "p95", "p99"] as const).map((k) => ({
                    title: k.toUpperCase() + (k === "rps" ? "" : " ms"),
                    render: (_: unknown, r: Report) =>
                      r.ok ? r[k].toFixed(2) : "—",
                  })),
                ]}
                expandable={{
                  expandedRowRender: (r) => (
                    <div className={css.samples}>
                      {r.samples.map((x, i) => (
                        <div key={i}>
                          #{i + 1} ·{" "}
                          {x.ok
                            ? "副本 " + x.node + " · " + x.ms.toFixed(2) + " ms"
                            : "失败"}
                        </div>
                      ))}
                    </div>
                  ),
                }}
              />
              <footer>
                展开行查看原始样本。分位数仅计成功请求，短测不用于推断真实 GPU
                性能。
              </footer>
            </>
          )}
        </section>
        {metal?.fp16 && (
          <section>
            <h2>
              Apple GPU 算子实验<Tag>MLX</Tag>
            </h2>
            <p>
              固定合成输入，单位为毫秒。量化误差按相对均方根计算，不代表模型任务准确率。
            </p>
            <Table
              rowKey="label"
              pagination={false}
              scroll={{ x: 520 }}
              columns={[
                { title: "精度", dataIndex: "label" },
                {
                  title: "权重 MiB",
                  render: (_, r) =>
                    ((r.weight_bytes || 0) / 1048576).toFixed(2),
                },
                { title: "耗时中位数", dataIndex: "median_ms" },
                {
                  title: "相对误差",
                  render: (_, r) =>
                    ((r.relative_rmse || 0) * 100).toFixed(2) + "%",
                },
              ]}
              dataSource={[
                { label: "FP16", ...metal.fp16 },
                { label: "INT8", ...metal.q8 },
                { label: "INT4", ...metal.q4 },
              ]}
            />
            <footer>
              同一设备解码　{metal.local_decode.median_ms} ms　·　跨进程传输{" "}
              {(metal.kv_bytes / 1048576).toFixed(1)} MiB KV 后解码　
              {metal.ipc_decode.median_ms} ms
            </footer>
            <footer>
              普通注意力　{metal.plain.median_ms} ms　·　融合实现　
              {metal.fused.median_ms} ms　·　回退复测　
              {metal.rollback.median_ms} ms
            </footer>
          </section>
        )}
      </>
    );
  }
  const weights = [s.a, s.b, s.c];
  return (
    <>
      {live ? <section><h2>OpenAI 流量管理</h2>{admin && <Button onClick={()=>edit(s)}>编辑规则</Button>}<p>请求按项目配额和每日预算准入。模型版本在模型管理中选择。</p></section> : <>
      {summary([
        [
          "在线副本",
          nodes.length ? nodes.filter((n) => n.healthy).length + " / 3" : "—",
        ],
        ["路由策略", strategies[s.strategy]],
        ["共享配额", s.strict ? "开启" : "关闭"],
        ["待核对", s.unresolved],
      ])}
      <section>
        <h2>
          模拟副本池{" "}
          {admin && (
            <Button
              icon={<SlidersHorizontal size={15} />}
              onClick={() => edit(s)}
            >
              编辑规则
            </Button>
          )}
        </h2>
        <p>
          权重为 0
          时排空副本。探测状态与在途数来自主网关，调度次数自进程启动累计。延迟自适应综合最近耗时、权重和在途数，每十次调度保留一次轮询。
        </p>
        <Table
          rowKey="id"
          dataSource={nodes}
          locale={{ emptyText: "网关暂不可用" }}
          pagination={false}
          scroll={{ x: 800 }}
          columns={[
            { title: "副本", render: (_, r) => "mock-" + r.id },
            {
              title: "状态",
              render: (_, r) => (
                <Tag
                  color={
                    !r.healthy || r.circuit === "open" ? "red" : weights[r.id - 1] ? "green" : "default"
                  }
                >
                  {!r.healthy ? "离线" : !weights[r.id - 1] ? "排空" :
                    r.circuit === "open" ? "熔断" : r.circuit === "half_open" ? "试探" : "可用"}
                </Tag>
              ),
            },
            { title: "权重", render: (_, r) => weights[r.id - 1] },
            { title: "在途", dataIndex: "active" },
            { title: "平滑延迟 ms", render: (_, r) => r.latency_ms ? r.latency_ms.toFixed(1) : "—" },
            { title: "连续故障", dataIndex: "failures" },
            { title: "调度次数", dataIndex: "calls" },
          ]}
        />
      </section>
      </>}
      <section>
        <h2>
          项目共享配额<Tag>规则 v{s.generation}</Tag>
        </h2>
        <p>
          {s.strict
            ? "启用后，协调服务不可用将拒绝新请求。"
            : "未执行共享限额，网关仍保留本地并发保护。"}
        </p>
        <div className={css.samples}>
          <div>
            每分钟请求　{s.reservations} / {s.rpm}
          </div>
          <div>
            每分钟 Token　{s.tokens} / {s.tpm}
          </div>
          <div>并发上限　{s.parallel}</div>
        </div>
      </section>
      <section>
        <h2>OpenAI 每日预算 <Tag>UTC</Tag></h2>
        <p>每天北京时间 08:00 重置。出站前按输入字节和最大输出预留，收到用量后结算。缺失用量的请求保留预留额。</p>
        <div className={css.samples}>
          <div>每日上限<br/><strong>{s.daily_usd ? "$"+s.daily_usd.toFixed(7) : "未设置"}</strong></div>
          <div>已结算估值<br/><strong>${s.settled_usd.toFixed(9)}</strong></div>
          <div>预留中 · {s.pending_calls} 条<br/><strong>${s.pending_usd.toFixed(7)}</strong></div>
        </div>
        {s.daily_usd > 0 && <p>剩余估值 ${Math.max(0,s.daily_usd-s.settled_usd-s.pending_usd).toFixed(9)} · 预留超过余额时拒绝新请求。</p>}
      </section>
      {draft && (
        <Modal
          open
          title="编辑流量规则"
          onCancel={() => edit(null)}
          footer={null}
        >
          <Form
            layout="vertical"
            initialValues={draft}
            onFinish={(v) => submit({ ...v, generation: draft.generation })}
          >
            <Form.Item hidden={live} name="strategy" label="路由策略">
              <Select
                options={Object.entries(strategies).map(([value, label]) => ({
                  value,
                  label,
                }))}
              />
            </Form.Item>
            <div className={css.fields}>
              {["a", "b", "c"].map((k, i) => (
                <Form.Item
                  hidden={live}
                  key={k}
                  name={k}
                  label={"副本 " + (i + 1) + " 权重"}
                  rules={[{ required: true }]}
                >
                  <InputNumber min={0} max={100} precision={0} />
                </Form.Item>
              ))}
            </div>
            <Form.Item name="daily_usd" label="OpenAI 每日预算（美元）" extra="0 表示不限额，独立于分钟配额。仅用于估算，实际费用以账单为准。" rules={[{required:true}]}>
              <InputNumber min={0} max={99999.9999999} precision={7} style={{width:"100%"}} />
            </Form.Item>
            <Form.Item name="strict" label="共享配额" valuePropName="checked">
              <Switch />
            </Form.Item>
            <div className={css.fields}>
              {["rpm", "tpm", "parallel"].map((k, i) => (
                <Form.Item
                  name={k}
                  key={k}
                  rules={[{ required: true }]}
                  label={["RPM", "TPM", "并发"][i]}
                >
                  <InputNumber
                    min={1}
                    max={[100000, 100000000, 16][i]}
                    precision={0}
                    style={{ width: "100%" }}
                  />
                </Form.Item>
              ))}
            </div>
            <Button type="primary" loading={pending} htmlType="submit">
              保存规则
            </Button>
          </Form>
        </Modal>
      )}
    </>
  );
}
