import { PathView, Resources } from "./VitalSigns";
import { Alert, Button, Tag } from "antd";
import { useQuery } from "@tanstack/react-query";
import axios from "axios";
import { Link } from "react-router-dom";

type Health = {
  sampledAt: string;
  ingress: Record<string,number>;
  nodes: Record<string, Record<string, number>>;
  database: { active: number; blocked: number; slow: number; idle_tx: number };
};

const peak = (seconds?: number) => seconds == null || seconds <= 0 ? "—" : (seconds*1000).toFixed(2)+" ms";

// 采集失败和实测故障分开显示，不能将缺失的指标计为健康。
function HealthScore({sample:s,clear}:{sample:Health;clear:boolean}){
  const nodes=Object.values(s.nodes);
  const expected=import.meta.env.VITE_NEXUS_DOCKER==="1"?4:3;
  const ready=s.ingress?.nexus_healthy_gateways;
  const pools=nodes.map(m=>({used:m.nexus_pool_acquired??m.hikaricp_connections_active,
    max:m.nexus_pool_max??m.hikaricp_connections_max,waiting:m.nexus_pool_max!=null?0:m.hikaricp_connections_pending}));
  const fresh=Math.abs(Date.now()-Date.parse(s.sampledAt))<30000;
  if(!fresh||s.ingress?.up!==1||ready==null||nodes.length!==expected||nodes.some(m=>m.up!==1)
    ||pools.some(m=>m.used==null||m.waiting==null||!(m.max>0))||s.database.blocked==null||s.database.slow==null)
    return <span>健康评分暂缺 · 采样不完整或超过 30 秒</span>;
  const checks:[string,number,boolean][]=[
    ["双网关就绪",30,ready>=2],["连接池无饱和或等待",20,pools.every(m=>m.used<m.max&&!m.waiting)],
    ["无告警或待确认规则",25,clear],
    ["主库无锁等待",15,!s.database.blocked],["无超过 300 ms 的查询",10,!s.database.slow],
  ];
  const score=checks.reduce((v,[,n,ok])=>v+(ok?n:0),0);
  return <div className="score-line">
    <b>运行健康评分　{score} / 100</b>
    <meter aria-label="运行健康评分" value={score} max={100} low={60} high={90} optimum={100}/>
    {checks.map(([title,n,ok])=><span key={title} className={ok?"":"fault"}>{title} {ok?n:0}/{n}</span>)}
  </div>;
}

/** 共享实时诊断轮询结果，避免驾驶舱重复请求监控与数据库。 */
export function CockpitScore({base}:{base:string}){
  const q=useQuery<Health>({queryKey:["runtime-health",base],enabled:false});
  const alerts=useQuery<{health:string;state:string}[]>({queryKey:["platform-alerts",base],enabled:false});
  if(!q.data||q.isError||!alerts.data?.length||alerts.isError||Date.now()-alerts.dataUpdatedAt>30000||
    alerts.data.some(rule=>rule.health!=="ok"||!["inactive","pending","firing"].includes(rule.state)))
    return <small>运行健康评分暂缺 · 诊断或告警采样不完整</small>;
  return <HealthScore sample={q.data} clear={alerts.data.every(rule=>rule.state==="inactive")}/>;
}

export default function RuntimeHealth({ base, auth, detail }: {
  base: string;
  auth: string;
  detail: boolean;
}) {
  const q = useQuery({
    queryKey: ["runtime-health", base],
    refetchInterval: 10000,
    retry: false,
    queryFn: async ({ signal }) => (await axios.get<Health>(base + "/runtime-health", {
      headers: { Authorization: auth, "X-Nexus": "console" }, signal, timeout: 4000,
    })).data,
  });
  const sample = q.data;
  const refresh = <Button size="small" loading={q.isFetching} onClick={() => q.refetch()}>刷新采样</Button>;
  if (q.isError) return <Alert type="warning" message="实时诊断暂不可用" action={refresh} />;
  if (!sample) return <p>正在读取连接池和主库状态…</p>;
  const db = sample.database;
  const time = new Date(sample.sampledAt).toLocaleTimeString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false });
  return (
    <section className="runtime-health" aria-label="实时性能诊断">
      <div className="line">
        <h2>实时性能诊断</h2>
        <div className="sample-time">北京时间 {time} {refresh}</div>
      </div>
      <PathView nodes={sample.nodes} ingress={sample.ingress} blocked={db.blocked}/>
      <div className="runtime-nodes">
        {Object.entries(sample.nodes).map(([name, m]) => {
          const active = m.nexus_pool_acquired ?? m.hikaricp_connections_active;
          const max = m.nexus_pool_max ?? m.hikaricp_connections_max;
          const valid = m.up === 1 && active != null && max > 0;
          const busy = valid && (active >= max || m.hikaricp_connections_pending > 0);
          return (
            <article key={name}>
              <div className="line">
                <strong>{name}</strong>
                <Tag color={m.up === 0 ? "error" : !valid ? "default" : busy ? "warning" : "success"}>
                  {m.up === 0 ? "采集失败" : !valid ? "暂无数据" : busy ? "连接紧张" : "采集正常"}
                </Tag>
              </div>
              <div>连接占用 <b>{valid ? active + " / " + max : "—"}</b></div>
              {valid && <meter aria-label={name + "连接占用"} value={active} max={max} />}
              <small>{name.startsWith("网关")
                ? "并发上限 " + (valid ? m.nexus_admission_limit ?? "—" : "—")
                : "等待连接 " + (valid ? m.hikaricp_connections_pending ?? "—" : "—")}</small>
              {name.startsWith("控制面") && valid && <>
                <small>心跳查询峰值 {peak(m.nexus_pulse_query_seconds_max)}</small>
                <small>预算归属读取峰值 {peak(m.nexus_pulse_owner_seconds_max)}</small>
              </>}
              {name.startsWith("网关") && valid && <>
                <small>在线工作节点 {m.nexus_workers_online ?? "—"}　排队 {m.nexus_batch_queued ?? "—"}</small>
                <small>待投递事件 {m.nexus_pending ?? "—"}</small>
              </>}
              {valid && <Resources m={m}/>}
            </article>
          );
        })}
      </div>
      <div className="line">
        <strong>PostgreSQL · 当前服务账号</strong>
        <span>活跃查询 {db.active}　锁等待 {db.blocked}　超过 300 ms {db.slow}　空闲事务 {db.idle_tx}</span>
      </div>
      {(db.blocked > 0 || db.slow > 0) && <Alert type="warning" message={db.blocked > 0
        ? "检测到锁等待，请先检查长事务与阻塞关系。" : "存在运行超过 300 ms 的查询，请结合请求链路检查执行计划。"} />}
      <div className="line">
        <small>每 10 秒更新一次。采集状态反映监控可达性，连接占用为当前快照。心跳分段峰值来自监控滚动窗口，不能相加。</small>
        <Link to={detail ? "/topology" : "/diagnosis"}>{detail ? "查看依赖拓扑" : "查看故障诊断"}</Link>
      </div>
    </section>
  );
}
