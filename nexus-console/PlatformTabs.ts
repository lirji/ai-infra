import {
  Network,
  Route,
  Database,
  FlaskConical,
  BadgeDollarSign,
  BookOpen,
} from "lucide-react";
export const platformTabs = [
  ["/nodes", "网关集群", Network],
  ["/benchmark", "基准评测", FlaskConical],
  ["/routing", "路由决策", Route],
  ["/cache", "语义缓存", Database],
  ["/budgets", "预算治理", BadgeDollarSign],
  ["/prompts", "提示词版本", BookOpen],
] as const;
