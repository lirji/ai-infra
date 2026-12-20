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
