import {Table,Tag} from "antd";
export type Row = Record<string, any>;
export type Save = (target: string, value: Row) => Promise<boolean>;
export const stamp = (v: string) =>
  new Date(v).toLocaleString("zh-CN", {
    hour12: false,
    timeZone: "Asia/Shanghai",
  });
export const cash = (v: number) => (v == null ? "—" : "$" + Number(v).toFixed(8));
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
export function grid(rows: Row[], keys: string, action?: (r: Row) => React.ReactNode) {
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
    columns.unshift({ title: "操作", fixed:"left", width:130, className:"rowTools", render: (_: any, r: Row) => action(r) });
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
export function exportReport(rows: Row[], name: string) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(rows, null, 2)], { type: "application/json" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = name + ".json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
