import {Tag,Table} from "antd";
import {Link} from "react-router-dom";
export type Row = Record<string, any>;
export type Snapshot = {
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
export const money = (n: number) => (n == null ? "—" : "$" + Number(n).toFixed(7));
export const date = (s: string) =>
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
export function grid(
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

export function NodeStatus({nodes,version}:{nodes:Row[];version:number}) {
  return (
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
  );
}

export function CacheStatus({counts,decisions,cutoff}:{counts:Row[];decisions:Row[];cutoff:number}) {
  const total = counts.reduce((a, x) => a + x.calls, 0),
    hits = counts.reduce(
      (a, x) =>
        a + (["generation", "rejected"].includes(x.source) ? 0 : x.calls),
      0,
    );
  return (
        <>
          <h2>
            近 24 小时 · 命中 {hits} / {total}
          </h2>
          <p>
            向量阈值 {cutoff}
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
  );
}
