import { useState } from "react";
import { Alert, Button, Tag } from "antd";
import { Link } from "react-router-dom";
import { LiveAlerts } from "./VitalSigns";

type Row = Record<string,any>;
const clock=(s:string|number)=>new Date(s).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false});
const percent=(n:number,total:number)=>total?(100*n/total).toFixed(1)+"%":"—";
const round=(n:number)=>n==null?"—":Number(n).toFixed(2);

export function Patrol({data:d,base,auth,download}:{data:Row;base:string;auth:string;download:()=>void}) {
  const samples:number[]=d.samples;
  const healthy=samples.filter(x=>x===2).length;
  const missing=samples.filter(x=>x<0).length;
  const state:Record<string,string>={RECOVERED:"已验证恢复",GAP:"证据中断",VERIFYING:"待验证"};
  return <>
    <section>
      <div className="line"><h2>入口自动巡检</h2><Button onClick={download}>导出巡检复盘</Button></div>
      <div className="trend-summary">
        <span>双节点 <b>{healthy}</b></span>
        <span>单节点 <b>{samples.filter(x=>x===1).length}</b></span>
        <span>无就绪节点 <b>{samples.filter(x=>x===0).length}</b></span>
        <span>缺测 <b>{missing}</b></span>
      </div>
      <div className="patrol-strip" aria-label="最近一小时巡检时间线">
        {samples.map((v,i)=><i key={i} className={["outage","single","healthy"][v]??"missing"}
          title={clock(Date.parse(d.start)+i*d.step*1000)+" · "+(v<0?"缺测":v+" 台就绪")}/>)}
      </div>
      <small>北京时间 {clock(d.start)} 起，每格 15 秒，按就绪节点最少值着色。绿色双机、橙色单机、红色无可用节点、灰色缺测。每 30 秒更新。</small>
      {missing>0 && <Alert type="warning" message="存在采集缺口，无法证明整个窗口连续可用。"/>}
      <div className="line"><h3>故障与恢复记录</h3><Link to="/diagnosis">查看项目诊断</Link></div>
      {!d.events.length && <p>已采集区间未观察到入口降级。</p>}
      {d.events.map((e:Row)=><div key={e.started}>
        <Tag color={e.state==="RECOVERED"?"green":"orange"}>{state[e.state]}</Tag>
        {clock(e.started)} · 最少 {e.minimum} 台就绪
        {e.ended && " · "+clock(e.ended)+" 确认恢复"}
        <p>{e.minimum===0?"优先检查入口连通性、主库探测和策略有效期。":"核对单节点摘流、换版时间和工作节点心跳。"}</p>
      </div>)}
      <small>首次异常后连续两格双机就绪才确认恢复。区间时间为采集窗口的结束时刻，短于采样间隔的故障可能遗漏。</small>
    </section>
    <LiveAlerts base={base} auth={auth}/>
  </>;
}

export function CapacityPlan({data}:{data:Row}) {
  const [growth,setGrowth]=useState(25);
  const [target,setTarget]=useState(70);
  const u=data.usage,l=data.limits;
  const required=(n:number)=>Math.ceil(n*(100+growth)/target);
  const rows=[["并发槽位",u.peak,l.parallel],["每分钟请求",u.rpm,l.rpm],["每分钟 Token",u.tpm,l.tpm]] as const;
  return <section>
    <div className="line"><h2>项目容量规划</h2><Link to="/fleet">查看资源限制</Link></div>
    <p>过去 24 小时完整分钟内有 {u.occupied} 个活跃分钟、{u.calls} 笔用量记录。活跃分钟折算并发 P95 为 {round(u.p95)}。</p>
    <div className="plan-controls">
      <label>预计增长 {growth}%<input aria-label="容量预计增长" type="range" min="0" max="200" step="5" value={growth} onChange={e=>setGrowth(+e.target.value)}/></label>
      <label>目标利用率 {target}%<input aria-label="容量目标利用率" type="range" min="40" max="95" step="5" value={target} onChange={e=>setTarget(+e.target.value)}/></label>
    </div>
    <div className="runtime-nodes">
      {rows.map(([name,peak,limit])=><article key={name}>
        <b>{name}</b><span>历史峰值 {round(peak)}</span>
        <span>配置 {limit} · 建议 {peak==null?"—":required(peak)}</span>
        {peak!=null && <Tag color={required(peak)>limit?"orange":"green"}>{required(peak)>limit?"缺口 "+(required(peak)-limit):"配置足够"}</Tag>}
      </article>)}
    </div>
    {u.timed<u.calls && <Alert type="warning" message="部分记录缺少耗时，负载可能低估。"/>}
    <small>按分钟内完成的请求总耗时折算并发。建议值按峰值乘以增长系数再除以目标利用率，未计入秒级突发或供应商限额。严格限流{l.strict?"已启用":"未启用"}，拖动不会修改配额。</small>
  </section>;
}

function Changes({changes}:{changes:Row[]}) {
  return <section><div className="line"><h2>近期变更</h2><Link to="/changes">完整时间线</Link></div>
    {!changes.length && "暂无变更"}
    {changes.slice(0,8).map(c=><div key={c.version} className="line"><span>v{c.version} · {c.action}</span><span>{c.actor} · {clock(c.created)}</span></div>)}
  </section>;
}

export function Releases({data:d}:{data:Row}) {
  const [revision,set]=useState<number>();
  const current=d.versions[0];
  if(!current)return <section><h2>发布管理</h2>暂无版本</section>;
  const other=d.versions.slice(1).find((v:Row)=>v.revision===revision)??d.versions[1];
  return <>
    <section>
      <div className="line"><h2>发布管理</h2><Link to="/models">灰度发布与回滚 →</Link></div>
      <div className="line">{d.nodes.map((n:Row)=><Tag key={n.node} color={n.online?"green":"red"}>网关 {n.node} · 策略 v{n.version} · {n.online?"在线":"离线"}</Tag>)}</div>
      {other && <label>对照版本　<select aria-label="对照发布版本" value={other.revision} onChange={e=>set(+e.target.value)}>
        {d.versions.slice(1).map((v:Row)=><option key={v.revision} value={v.revision}>v{v.revision} · {v.model}</option>)}
      </select></label>}
      <div className="runtime-nodes">
        {[current,other].filter(Boolean).map((v:Row)=><article key={v.revision}>
          <b>{v===current?"当前":"对照"} v{v.revision} · {v.model}</b>
          <span>{v.automatic?"自动回退":v.baseline?"灰度 "+v.percent+"% · 基线 v"+v.baseline:"全量发布"}</span>
          <span>用量 {v.calls} 笔 · 失败 {v.failed} 笔</span>
          <span>成功率 {percent(v.succeeded,v.succeeded+v.failed)} · 成功 P95 {v.p95==null?"—":v.p95+" ms"}</span>
          <small>{clock(v.created)}</small>
        </article>)}
      </div>
      <small>近 7 天按实际执行版本统计，成功率仅含明确成功和失败。网关策略版本与模型发布版本独立。实际变更仍需在模型发布页确认。</small>
    </section>
    <Changes changes={d.changes.filter((c:Row)=>/REGISTER|CANARY|PUBLISH|ROLLBACK|RELEASE|REVISION|DEPLOY/.test(c.action))}/>
  </>;
}

export function Settings({data:d}:{data:Row}) {
  const l=d.limits,p=d.routing,g=d.guard;
  const entries=[
    ["路由策略","/routing","v"+p.version+" · "+(p.shadow?"观察模式":"生效模式"),"质量差阈值 "+p.gap+" · 相似度 "+p.cutoff],
    ["共享限流","/fleet","版本 "+l.generation+" · "+(l.strict?"严格":"非严格"),"RPM "+l.rpm+" · TPM "+l.tpm+" · 并发 "+l.parallel],
    ["渠道与选路","/channels",g.preference??"BALANCED","密钥 RPM "+(g.keyRpm||"未设")+" · 模型 RPM "+(g.modelRpm||"未设")],
    ["输入输出保护","/security",g.version?"v"+g.version:"默认配置","注入检查 "+(g.injection?"开":"关")+" · 输出检查 "+(g.inspect?"开":"关")],
    ["费用与预算","/budgets","每日上限 "+(l.daily_usd==null?"未设":"$"+l.daily_usd),"待核 "+l.unresolved+" 笔"],
  ];
  return <><section><h2>配置中心 · 当前项目</h2>
    <div className="runtime-nodes model-cards">{entries.map(([name,path,summary,detail])=>
      <article key={path}><b>{name}</b><span>{summary}</span><small>{detail}</small><Link to={path}>管理配置 →</Link></article>)}</div>
    <small>编辑沿用各模块的权限、版本校验和审计。策略值按当前项目隔离。</small>
  </section><Changes changes={d.changes}/></>;
}
