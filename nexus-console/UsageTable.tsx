import {Table, Tag, Typography} from "antd";
import {localEndpoint} from "./endpoints";

export type Usage = {
  cursor_us?: number;
  trace_id: string | null;
  strategy: string | null;
  replica: number | null;
  upstream_status: number | null;
  queue_ms: number | null;
  admission_ms: number | null;
  header_ms: number | null;
  matches?: number;
  id: string;
  created: string;
  model: string;
  input_tokens: number | null;
  output_tokens: number | null;
  cached_tokens: number | null;
  estimated_usd: number | null;
  first_ms: number | null;
  duration_ms: number;
  outcome: string;
  revision: number;
};
export const stamp = (s: string) =>
  new Date(s).toLocaleString("zh-CN", {
    timeZone: "Asia/Shanghai",
    hour12: false,
  });
export const usd = (n: number | null) => n == null ? "—" : "$" + n.toFixed(9);
export const num = (n: number | null) => (n == null ? "—" : n.toLocaleString("zh-CN"));

export function UsageTable({rows,path,trace,platform}: {
  rows:Usage[]; path:string; trace:string; platform:boolean
}) {
  const state: Record<string, string> = {
    SUCCEEDED: "成功",
    CANCELLED: "已取消",
    FAILED: "失败",
    UNKNOWN: "待核对",
  };
  return (
    <Table
      size="middle"
      pagination={false}
      scroll={{ x: path === "/usage" ? 1050 : 780 }}
      rowKey="id"
      dataSource={rows}
      locale={{ emptyText: trace ? "本项目没有匹配的请求" : "暂无请求，前往在线调试发送第一条消息" }}
      columns={[
        { title: "接收时间 · 北京", dataIndex: "created", render: stamp },
        { title: "模型", dataIndex: "model" },
        { title: "版本", dataIndex: "revision", render: (v) => "v" + v },
        {
          title: "状态",
          dataIndex: "outcome",
          render: (v) => (
            <Tag
              bordered={false}
              color={
                v === "SUCCEEDED" ? "green" : v === "FAILED" ? "red" : "orange"
              }
            >
              {state[v]}
            </Tag>
          ),
        },
        { title: "输入", dataIndex: "input_tokens", render: num },
        { title: "输出", dataIndex: "output_tokens", render: num },
        ...(path === "/usage" ? [
          { title: "缓存输入", dataIndex: "cached_tokens", render: num },
          { title: "预估 USD", dataIndex: "estimated_usd", render: usd },
        ] : []),
        { title: "首字 ms", dataIndex: "first_ms", render: num },
        { title: "总耗时 ms", dataIndex: "duration_ms", render: num },
      ]}
      expandable={{
        expandedRowRender: (row) => (
          <div className="trace-detail">
            <div>请求编号　<Typography.Text copyable>{row.id}</Typography.Text></div>
            {row.trace_id && <>
              <div>链路编号　<Typography.Text copyable>{row.trace_id}</Typography.Text>
                {platform && <a target="_blank" rel="noreferrer" href={localEndpoint("15")+"/trace/"+row.trace_id}>　查看链路 ↗</a>}</div>
              <div>策略 {row.strategy}　{row.replica ? "mock-" + row.replica : row.model}　上游 HTTP {row.upstream_status ?? "—"}</div>
              {[["排队",row.queue_ms],["配额",row.admission_ms],["响应头",row.header_ms],["首字",row.first_ms],["总耗时",row.duration_ms]].map(([title,n])=>typeof n==="number"&&<div key={title} className="rank"><span>{title}</span><meter max={Math.max(1,row.duration_ms,n)} value={n}/>{n} ms</div>)}
              <div>排队 {num(row.queue_ms)} ms　配额检查 {num(row.admission_ms)} ms　等待响应头 {num(row.header_ms)} ms</div>
            </>}
          </div>
        ),
      }}
    />
  );
}
