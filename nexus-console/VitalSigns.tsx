import { Alert, Tag } from "antd";
import axios from "axios";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Fragment } from "react";

type Metrics = Record<string, number>;
type Rule = { health:string; state:string; severity:string; summary:string; name:string };
const number = (n:number) => n == null ? "—" : n.toLocaleString();
const format = (n:number, unit:string, scale=1) => n==null ? "—" : (n*scale).toFixed(1)+unit;

export function LiveAlerts({base,auth}:{base:string;auth:string}) {
  const q=useQuery({queryKey:["platform-alerts",base],refetchInterval:15000,retry:false,
    queryFn:async ({signal})=>(await axios.get<Rule[]>(base+"/alerts?runtime=true",{
      signal,headers:{Authorization:auth},timeout:4000})).data});
  const alerts=(q.data??[]).filter(r=>r.health!=="ok"||r.state!=="inactive")
    .sort((a,b)=>Number(b.state==="firing")-Number(a.state==="firing"));
  return <section className="live-alerts">
    <div className="line">
      <h2>实时告警</h2>
      <span><Link to="/patrol">巡检复盘</Link>　<Link to="/incidents">进入告警处置 →</Link></span>
    </div>
    {q.isError ? <Alert type="warning" message="监控规则暂不可用"/> : !q.data ? "正在采集规则…" :
      <><div><Tag color={alerts.length?"orange":"green"}>{alerts.length} 条需关注</Tag>
        共 {q.data.length} 条规则 · 每 15 秒更新　<Link to="/health">全部规则</Link></div>
        {alerts.map(r=><div key={r.name}>
          <Tag color={r.state==="firing"?"red":"orange"}>{r.health!=="ok"?"执行异常":r.state==="pending"?"观察中":"告警中"}</Tag>
          {r.summary || r.name} · {r.severity}
        </div>)}</>}
  </section>;
}

export function PathView({nodes,ingress,blocked}:{nodes:Record<string,Metrics>;ingress:Metrics;blocked:number}) {
  const gateways=Object.entries(nodes).filter(([name])=>name.startsWith("网关"));
  const controls=Object.entries(nodes).filter(([name])=>name.startsWith("控制面"));
  const ready=ingress?.up===1 ? ingress.nexus_healthy_gateways : undefined;
  const active=gateways.every(([,m])=>m.up===1 && m.nexus_active!=null)
    ? gateways.reduce((sum,[,m])=>sum+m.nexus_active,0) : undefined;
  const online=controls.filter(([,m])=>m.up===1).length;
  const card=(title:string,desc:string,ok?:boolean)=><div className="path-node">
    <span><i className={ok==null?"unknown":ok?"up":"down"}/>{title}</span><b>{desc}</b></div>;
  return <div>
    <div className="line"><h3>实时服务拓扑</h3><span>在途请求 {active??"—"}　备用接流 {ingress?.up!==1 || ingress.nexus_gateway_spare_serving==null?"—":ingress.nexus_gateway_spare_serving?"是":"否"}</span></div>
    <div className="live-path">
      {card("推理入口",ready==null?"未采集":ready+" / 2 就绪",ready==null?undefined:ready>=2)}
      <span aria-hidden>→</span>
      <div className="path-stack">{gateways.map(([name,m])=><Fragment key={name}>
        {card(name,m.up===1?"在途 "+number(m.nexus_active)+" / "+number(m.nexus_admission_limit):"采集不可用",
          m.up==null?undefined:m.up===1 && m.nexus_policy>0)}
      </Fragment>)}</div>
      <span aria-hidden>⇄</span>
      {card("控制面",online+" / "+controls.length+" 可采集",controls.some(([,m])=>m.up==null)?undefined:online===controls.length)}
      <span aria-hidden>⇄</span>
      {card("PostgreSQL",blocked+" 个锁等待",blocked===0)}
    </div>
    <small>入口按就绪数标记，网关按采集与策略有效性标记。服务连线表示依赖关系，不代表逐请求追踪。</small>
  </div>;
}

export function Resources({m}:{m:Metrics}) {
  const total=m.nexus_cache_hits_total+m.nexus_cache_misses_total;
  return m.process_cpu_usage!=null ? <>
    <small>进程 CPU {format(m.process_cpu_usage,"%",100)}　堆使用 {format(m.jvm_memory_used_bytes," MiB",1/1048576)}</small>
    <small>磁盘可用 {format(m.disk_free_bytes," GiB",1/1073741824)}　取连接峰值 {format(m.hikaricp_connections_acquire_seconds_max," ms",1000)}</small>
  </> : m.nexus_cache_hits_total!=null ? <>
    <small>启动后缓存查找命中率 {total>0?format(m.nexus_cache_hits_total/total,"%",100):"—"}</small>
    <small>就绪库探测失败 {number(m.nexus_readiness_db_errors_total)} 次</small>
  </> : null;
}
