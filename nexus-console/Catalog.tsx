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
import { platformTabs } from "./PlatformTabs";
export const centers = [
  ["运行总览", ["/", "/cockpit", "/topology", "/reliability"]],
  ["模型中心", ["/models", "/releases", "/catalog", "/profiles"]],
  ["网关管理", ["/channels", "/fleet", "/nodes", "/tickets"]],
  ["智能路由", ["/routing", "/simulate","/lab-routing"]],
  ["Prompt 中心", ["/templates", "/prompts", "/compare"]],
  ["推理管理", ["/queue", "/cache", "/lab"]],
  ["资源管理", ["/cluster", "/capacity", "/planner", "/tco"]],
  ["质量评测", ["/datasets", "/benchmark", "/eval", "/ranking", "/quality"]],
  [
    "成本中心",
    ["/cost", "/finops","/monthly", "/budgets", "/billing", "/forecast", "/savings"],
  ],
  ["安全中心", ["/security", "/risks", "/expiry"]],
  ["可观测中心", ["/health", "/usage", "/latency", "/trace"]],
  ["运维中心", ["/patrol", "/incidents","/recovery", "/diagnosis", "/drills", "/events"]],
  ["开发者中心", ["/developer", "/chat", "/keys", "/sdk"]],
  ["系统管理", ["/settings", "/access", "/changes"]],
] as const;
export const evolutionTabs = [
  ["/profiles", "能力矩阵", Boxes],
  ["/tickets", "幂等请求", Layers],
  ["/trace", "链路检索", Network],
  ["/events", "事件投递", Activity],
  ["/changes", "变更时间线", ListChecks],
  ["/expiry", "密钥到期", KeyRound],
  ["/quality", "质量趋势", ChartNoAxesCombined],
  ["/forecast", "费用预测", Wallet],
  ["/savings", "节约分析", Wallet],
  ["/tco", "算力成本对比", GitCompare],
  ["/reliability", "错误预算", Activity],
  ["/compare", "模板对比", GitCompare],
  ["/sdk", "SDK 下载", Terminal],
] as const;
export const studioTabs = [
  ["/recovery", "恢复与审批", Layers],
  ["/lab-routing", "路由实验室", GitCompare],
  ["/monthly", "运营月报", Wallet],
  ["/patrol", "自动巡检", Activity],
  ["/releases", "发布管理", Layers],
  ["/capacity", "容量规划", ChartNoAxesCombined],
  ["/settings", "配置中心", ListChecks],
  ["/cockpit", "全局实时驾驶舱", ChartNoAxesCombined],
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
  release=false,
) {
  if(to==="/recovery")return platform||release;
  if (evolutionTabs.some((x) => x[0] === to)) return platform || to === "/sdk";
  if (studioTabs.some((x) => x[0] === to))
    return platform || to === "/developer";
  if (to === "/keys") return issue;
  if (to === "/billing") return live && billing;
  if (["/incidents", "/access"].includes(to)) return live && platform;
  if (!live) return !platformTabs.some((t) => t[0] === to);
  return to !== "/lab" && (platform || !["/nodes", "/prompts"].includes(to));
}
