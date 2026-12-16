import {
  Activity,
  Boxes,
  ChartNoAxesCombined,
  KeyRound,
  Layers,
  ListChecks,
  Terminal,
  Wallet,
  ShieldCheck,
  BookOpen,
  GitCompare,
  Network,
} from "lucide-react";
import { platformTabs } from "./Platform";
export const centers = [
  ["运行总览", ["/", "/topology"]],
  ["模型中心", ["/models", "/catalog"]],
  ["网关管理", ["/channels", "/fleet", "/nodes"]],
  ["智能路由", ["/routing", "/simulate"]],
  ["Prompt 中心", ["/templates", "/prompts"]],
  ["推理管理", ["/queue", "/cache", "/lab"]],
  ["资源管理", ["/cluster", "/planner"]],
  ["质量评测", ["/datasets", "/benchmark", "/eval", "/ranking"]],
  ["成本中心", ["/cost", "/finops", "/budgets", "/billing"]],
  ["安全中心", ["/security", "/risks"]],
  ["可观测中心", ["/health", "/usage", "/latency"]],
  ["运维中心", ["/incidents", "/diagnosis", "/drills"]],
  ["开发者中心", ["/developer", "/chat", "/keys"]],
  ["系统管理", ["/access"]],
] as const;
export const studioTabs = [
  ["/topology", "依赖拓扑", Network],
  ["/catalog", "模型对比", Boxes],
  ["/channels", "渠道与限流", Layers],
  ["/simulate", "策略模拟", GitCompare],
  ["/templates", "模板库", BookOpen],
  ["/queue", "批量队列", Layers],
  ["/planner", "显存规划", Boxes],
  ["/datasets", "数据集版本", ListChecks],
  ["/ranking", "模型排行", ChartNoAxesCombined],
  ["/finops", "月度分摊", Wallet],
  ["/security", "安全策略", ShieldCheck],
  ["/risks", "风险事件", KeyRound],
  ["/latency", "耗时分解", Activity],
  ["/diagnosis", "故障诊断", Activity],
  ["/drills", "演练中心", ListChecks],
  ["/developer", "接入指南", Terminal],
] as const;
export function visible(
  to: string,
  platform: boolean,
  live: boolean,
  issue: boolean,
  billing: boolean,
) {
  if (studioTabs.some((x) => x[0] === to))
    return platform || to === "/developer";
  if (to === "/keys") return issue;
  if (to === "/billing") return live && billing;
  if (["/incidents", "/access"].includes(to)) return live && platform;
  if (!live) return !platformTabs.some((t) => t[0] === to);
  return to !== "/lab" && (platform || !["/nodes", "/prompts"].includes(to));
}
