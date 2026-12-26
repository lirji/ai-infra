import {Table,Tag} from "antd";
export type Row = Record<string, any>;
export const money = (n: number) =>
  n == null
    ? "—"
    : "$" +
      Number(n)
        .toFixed(9)
        .replace(/0{1,6}$/, "");
export const time = (s: string) =>
  new Date(s).toLocaleString("zh-CN", { hour12: false, timeZone:"Asia/Shanghai" });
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
export function grid(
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
          ? [{ title: "操作", fixed:"right" as const, width:130, className:"rowTools", render: (_: any, r: Row) => action(r) }]
          : []),
      ]}
    />
  );
}
