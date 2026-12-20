import {Knowledge,Retention,Playground} from "./Continuity";
import {Intelligence} from "./Intelligence";
import {ConfigProvider,theme} from "antd";
import {ForecastRisk,Board,Deck,Replay,Daily,CostReport,Recovery,RoutingLab,Signals} from "./Suite";
import { Operations, Requests } from "./ConsoleOps";
import { Patrol, Releases, Settings, CapacityPlan } from "./Management";
import { LiveAlerts } from "./VitalSigns";
import TrendsPanel from "./Trends";
import { Cockpit, Diagnosis } from "./Cockpit";
import RuntimeHealth, { CockpitScore } from "./RuntimeHealth";
import {lazy,useState} from "react";
import {Alert,App,Button,Spin} from "antd";
import {grid,exportReport,type Row,type Save} from "./StudioTable";
import {Planner,Benchmark,Topology,Latency,Developer,Drills} from "./StudioTools";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import axios from "axios";
import "./studio.css";

const Guard=lazy(()=>import("./StudioRules"));
const Documents=lazy(()=>import("./StudioDocuments"));

const sources: Record<string, string> = {
  "/recovery": "/suite/recovery",
  "/patrol": "/patrol",
  "/releases": "/governance/releases",
  "/capacity": "/governance/capacity",
  "/settings": "/governance/settings",
  "/risks": "/governance/guard",
  "/security": "/governance/guard",
  "/channels": "/governance/guard",
  "/datasets": "/governance/datasets",
  "/templates": "/governance/templates",
  "/catalog": "/governance/performance",
  "/finops": "/governance/costs",
  "/cockpit": "/governance/cockpit",
  "/diagnosis": "/governance/diagnosis",
  "/queue": "/ops/live",
  "/latency": "/ops/incidents",
  "/topology": "/platform",
  "/simulate": "/platform",
  "/ranking": "/platform",
  "/drills": "/ops/live",
};
export default function Studio({
  path,
  base,
  auth,
  project,
}: {
  path: string;
  base: string;
  auth: string;
  project: Row;
}) {
  const [busy, lock] = useState(false);
  const [dark,toggle]=useState(()=>{try{return path==="/cockpit"&&localStorage.getItem("ops.dark")==="1"}catch{return false}});
  const { message } = App.useApp();
  const headers = { Authorization: auth, "X-Nexus": "console" };
  const source = sources[path];
  const q = useQuery({
    queryKey: ["studio", base, path],
    enabled: !!source,
    refetchOnWindowFocus: false,
    retry: (attempt, error) =>
      attempt < 1 &&
      axios.isAxiosError(error) &&
      (!error.response || error.response.status >= 500),
    refetchInterval: ["/recovery","/patrol","/releases","/settings","/capacity"].includes(path) ? 30000 : ["/topology", "/queue", "/cockpit"].includes(path) ? 10000 : false,
    queryFn: async ({ signal }) =>
      (await axios.get(base + source, { headers, signal, timeout: 10000 }))
        .data,
  });
  const save: Save = async (target, body) => {
    if (busy) return false;
    lock(true);
    try {
      await axios.post(base + target, body, { headers, timeout: 10000 });
      message.success("保存成功");
      await q.refetch();
      return true;
    } catch (e: any) {
      const code = e.response?.status;
      message.error(
        code === 409
          ? "版本已变更，请保留草稿并刷新后合并"
          : code === 400
            ? "内容不符合要求，请检查名称、范围和样本重复"
            : code === 403
              ? "权限不足，请核对项目"
              : "提交结果未知，请先核对历史记录",
      );
      return false;
    } finally {
      lock(false);
    }
  };
  const d = q.data;
  function content() {
    if(path==="/monthly")return <CostReport base={base} auth={auth}/>;
    if(path==="/lab-routing")return <RoutingLab base={base} auth={auth}/>;
    if (path === "/planner") return <Planner />;
    if (path === "/developer") return <><Developer project={project}/><Playground/></>;
    if (q.isError)
      return (
        <Alert
          type="error"
          message="项目数据读取失败"
          action={<Button onClick={() => q.refetch()}>重试</Button>}
        />
      );
    if (!d) return <Spin />;
    switch (path) {
      case "/recovery":return <Recovery key={d.plan.version} data={d} base={base} auth={auth}/>;
      case "/patrol": return <><Patrol data={d} base={base} auth={auth} download={()=>exportReport([d],"patrol")}/><Daily base={base} auth={auth}/></>;
      case "/settings": return <><Settings data={d}/><Retention base={base} auth={auth}/><Operations key={base} base={base} auth={auth} data={d}/></>;
      case "/releases": return <Releases data={d}/>;
      case "/capacity": return <><CapacityPlan data={d}/><ForecastRisk base={base} auth={auth}/></>;
      case "/cockpit":
        return <>
          <Cockpit dark={dark} onTheme={()=>{toggle(!dark);try{localStorage.setItem("ops.dark",dark?"0":"1")}catch{}}} data={d} refresh={() => q.refetch()} loading={q.isFetching}/>
          <CockpitScore base={base}/>
          <LiveAlerts base={base} auth={auth}/>
          <Deck base={base} panels={[
            <TrendsPanel base={base} auth={auth}/>,<Board base={base} auth={auth}/>,
            <Replay base={base} auth={auth}/>,<Requests base={base} auth={auth}/>,
            <RuntimeHealth base={base} auth={auth} detail={false}/>,<Intelligence base={base} auth={auth}/>
          ]}/>
        </>;
      case "/topology":
        return <><Topology data={d} /><RuntimeHealth base={base} auth={auth} detail={false} /></>;
      case "/security":
      case "/channels":
      case "/risks":
        return (
          <Guard
            key={d.guard.version || 0}
            data={d}
            {...{ path, project, save, busy }}
          />
        );
      case "/datasets":
      case "/templates":
        return (
          <Documents
            rows={d}
            dataset={path === "/datasets"}
            {...{ save, busy }}
          />
        );
      case "/simulate":
      case "/ranking":
        return <Benchmark data={d} ranking={path === "/ranking"} />;
      case "/drills":
        return <Drills data={d} />;
      case "/latency":
        return (
          <Latency
            items={d.diagnostics.map((r: Row) => ({
              ...r,
              stage: r.diagnosis,
            }))}
          />
        );
      case "/catalog":
        return (
          <section>
            <h2>近 7 天模型与题型</h2>
            <p>对照服务耗时、缓存复用和已估费用。不同任务构成会影响对比。</p>
            {grid(
              d,
              "model category calls errors first_ms p95 hits saved usd unknown",
            )}
          </section>
        );
      case "/queue":
        return (
          <>
            <section>
              <h2>按优先级查看批任务</h2>
              <p>每 10 秒刷新。结果未知的任务请先核账，避免重复调用。</p>
              {grid(
                d.lanes,
                "priority batches units waiting running failed uncertain age",
              )}
              <Link to="/chat">管理自己的批量任务</Link>
            </section>
            <section>
              <h2>执行进程</h2>
              {grid(d.nodes, "node online workers queued seen")}
            </section>
          </>
        );
      case "/finops":
        return (
          <section>
            <div className="line">
              <h2>近 6 个 UTC 自然月</h2>
              <Button
                disabled={!d.length}
                onClick={() => exportReport(d, "monthly-cost")}
              >
                导出分摊表
              </Button>
            </div>
            <p>
              按密钥当前部门和模型分摊。最多 300
              行，有待核费用时不显示成功单位成本。
              <Link to="/billing">核对账单</Link>
            </p>
            {grid(
              d.map((r: Row) => ({ ...r, unit: r.unresolved ? null : r.unit })),
              "month department model calls usd pending unresolved unit",
            )}
          </section>
        );
      case "/diagnosis":
        return (
          <>
            {d.evidence && <><Knowledge base={base} auth={auth} rows={d.evidence}/><Signals rows={d.evidence}/><Diagnosis rows={d.evidence} /></>}
            <RuntimeHealth base={base} auth={auth} detail />
            <section>
              <div className="line">
                <h2>近 7 天失败聚类</h2>
                <Button
                  onClick={() =>
                    exportReport(
                      [{ time: new Date().toISOString(), ...d }],
                      "incident-report",
                    )
                  }
                >
                  导出故障报告
                </Button>
              </div>
              <p>
                按网关、模型、状态码和策略版本汇总。
                <Link to="/latency">查看耗时分解</Link>
              </p>
              {grid(
                d.clusters,
                "node model status policy reason calls categories first_seen last_seen",
              )}
            </section>
            <section>
              <h2>共享数据库等待情况</h2>
              <p>
                当前采样，不展示连接串和 SQL
                正文。锁等待时优先核对阻塞事务，再判断是否扩容。
              </p>
              {grid(
                d.database,
                "state wait_type wait_event sessions blocked active_ms",
              )}
            </section>
          </>
        );
    }
  }
  return (
    <div key={path} className={dark?"studio night":"studio"} data-studio={path}>
      <ConfigProvider theme={{algorithm:dark?theme.darkAlgorithm:theme.defaultAlgorithm}}>{content()}</ConfigProvider>
    </div>
  );
}
