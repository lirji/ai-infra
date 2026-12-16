import { localEndpoint } from "./endpoints";
import { useState } from "react";
import { Alert, App, Button, Empty, Segmented, Select, Spin, Table, Tag } from "antd";
import { useQuery } from "@tanstack/react-query";
import axios from "axios";
import css from "./insights.module.css";

type Cost = {
  day: string; model: string; calls: number; priced: number;
  input: number | null; cached: number | null; output: number | null;
  usd: number | null; saved: number | null;
};
type Sample = {
  details?: string | null;
  run_id: string; variant: string; title: string; passed: boolean;
  dataset: string; created: string; duration_ms: number;
  estimated_usd: number | null; request_id: string | null; revision: number | null;
};
type Data = {
  today: string; admin: boolean; costs: Cost[]; samples: Sample[];
  budget: { daily_usd: number; settled_usd: number; pending_usd: number; pending_calls: number };
  quality: {eligible: number; failed: number; cancelled: number; unknown: number; timed: number; p95: number | null};
};

const usd = (value: number | null) => value == null ? "—" : "$" + value.toFixed(9).replace(/0{1,2}$/, "");
function total(rows: Cost[], field: "saved" | "usd") {
  return rows.some(r => r[field] != null) ? rows.reduce((a,r) => a+(r[field] ?? 0),0) : null;
}
function stats(items: [string, string | number][]) {
  return <section className={"stats "+css.stats}>
    {items.map(([label,value])=><div key={label}><small>{label}</small><strong>{value}</strong></div>)}
  </section>;
}

function CostView({data,days,change}:{data:Data;days:number;change:(n:number)=>void}) {
  const {costs, budget:b}=data;
  const priced=costs.reduce((a,r)=>a+r.priced,0);
  const calls=costs.reduce((a,r)=>a+r.calls,0);
  const ratio=b.daily_usd ? (b.settled_usd+b.pending_usd)/b.daily_usd : null;
  const points=Array.from({length:days},(_,i)=>{
    const day=new Date(Date.parse(data.today)+(i-days+1)*86400000).toISOString().slice(0,10);
    const rows=costs.filter(r=>r.day===day);
    return {day, amount:total(rows,"usd"), missing:rows.some(r=>r.calls>r.priced), active:!!rows.length};
  });
  const peak=Math.max(0,...points.map(p=>p.amount??0));
  const past=points.slice(0,-1);
  const forecast=past.filter(p=>p.active).length>=3 && !past.some(p=>p.missing)
    ? past.reduce((a,p)=>a+(p.amount??0),0)*30/past.length : null;
  return <>
    {stats([["期间估算 · USD",usd(total(costs,"usd"))],["已估算 / 请求",priced+" / "+calls],
      ["缓存节省估值",usd(total(costs,"saved"))],["30 天外推",usd(forecast)]])}
    <section>
      <h2>OpenAI 每日费用
        <Segmented options={[{value:7,label:"7 天"},{value:30,label:"30 天"}]} value={days} onChange={change}/>
      </h2>
      <p>UTC 自然日 · 仅累计费用明细完整的请求。橙色标记表示当日有未估算记录。</p>
      {calls ? <div className={css.chart}>
        {points.map((p,i)=><div className={css.point} key={p.day} title={p.day+" · "+(p.active?usd(p.amount):"无请求")}>
          {p.amount===peak && peak>0 && days===7 && <small>{usd(peak)}</small>}
          <div className={css.bar} style={{height:peak && p.amount?Math.max(2,100*p.amount/peak)+"%":2,background:p.amount?"#315adb":"#dfe6f6",borderTop:p.missing?"4px solid #d97706":undefined}}/>
          <span>{days===7 || i%6===0 || i===days-1 ? p.day.slice(5):""}</span>
        </div>)}
      </div> : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="所选期间暂无 OpenAI 请求"/>}
      <footer>外推使用所选区间内已结束自然日的日均费用。至少需要 3 个有请求的完整日期，存在未知费用时暂停预测。</footer>
    </section>
    <section>
      <h2>今日预算 <Tag>{ratio==null?"未设上限":(ratio*100).toFixed(1)+"% 已占用"}</Tag></h2>
      {ratio!=null && ratio>=.8 && <Alert type={ratio>=1?"error":"warning"} showIcon message={ratio>=1?"预算已耗尽":"预算占用已达 80%"}/>}
      <p>已结算 {usd(b.settled_usd)}　预留 {usd(b.pending_usd)}（{b.pending_calls} 条）　上限 {b.daily_usd?usd(b.daily_usd):"未设置"}</p>
      <a href="#/fleet">前往流量管理调整预算 →</a>
    </section>
    <section>
      <h2>按日期与模型核对</h2>
      <Table<Cost> size="middle" scroll={{x:820}} rowKey={r=>r.day+r.model}
        dataSource={[...costs].reverse()} pagination={{pageSize:10,hideOnSinglePage:true}} columns={[
          {title:"日期",dataIndex:"day"},{title:"模型",dataIndex:"model"},
          {title:"已估算 / 总数",render:(_,r)=>r.priced+" / "+r.calls},
          {title:"输入 / 缓存 / 输出",render:(_,r)=>[r.input,r.cached,r.output].map(x=>x??"—").join(" / ")},
          {title:"费用估值",dataIndex:"usd",render:usd},{title:"缓存节省",dataIndex:"saved",render:usd}
        ]}/>
    </section>
  </>;
}

type Rule = {name:string; state:string; health:string; summary:string};
function Health({data,base,auth}:{data:Data;base:string;auth:string}){
  const rules=useQuery({queryKey:["alerts",base],enabled:data.admin,refetchInterval:15000,
    queryFn:async ({signal})=>(await axios.get<Rule[]>(base+"/alerts",{signal,headers:{Authorization:auth},timeout:3000})).data});
  const q=data.quality;
  const ok=q.eligible ? 1-q.failed/q.eligible:null;
  const checks=[
    {name:"请求成功率",target:"≥ 99%",value:ok==null?"—":(100*ok).toFixed(2)+"%",count:q.eligible,pass:q.failed*100<=q.eligible},
    {name:"首字延迟 P95",target:"≤ 3000 ms",value:q.p95==null?"—":q.p95+" ms",count:q.timed,pass:q.p95!=null && q.p95<=3000}
  ];
  return <>
    {stats([["有效请求",q.eligible],["失败",q.failed],["取消",q.cancelled],["终态未知",q.unknown]])}
    <section>
      <h2>服务目标 <Tag>最近 24 小时</Tag></h2>
      <p>按项目统计。成功率只计算成功和失败请求，首字延迟仅纳入有计时的成功请求。</p>
      {checks.map(c=><div key={c.name} className={css.check}>
        <div><b>{c.name}</b><p>目标 {c.target} · {c.count} 条样本</p></div>
        <strong>{c.value}</strong>
        {c.count<20?<Tag>样本不足</Tag>:c.pass?<Tag color="green">达标</Tag>:<Tag color="red">未达标</Tag>}
      </div>)}
      <footer>每项满 20 条才判断是否达标。可用失败次数 {Math.max(0,Math.floor(q.eligible/100)-q.failed)} 次，按当前有效请求数计算。</footer>
    </section>
    {data.admin && <section>
      <h2>网关告警 <Tag>全局 · 15 秒刷新</Tag></h2>
      {rules.isError?<Alert type="warning" message="无法读取告警规则，请检查 Prometheus 服务"/>:
       rules.data?rules.data.map(rule=>{
        const label=rule.health!=="ok"?"规则异常":rule.state==="inactive"?"正常":rule.state==="pending"?"观察中":rule.state==="firing"?"告警中":"未知";
        return <div className={css.check} key={rule.name}>
          <div>{rule.summary}</div>
          <Tag color={label==="正常"?"green":label==="观察中"?"orange":"red"}>{label}</Tag>
        </div>;
      }):<Spin/>}
    </section>}
    {data.admin && import.meta.env.VITE_NEXUS_DOCKER === "1" && <section>
      <h2>平台运维 <Tag>本机 Docker · 全局</Tag></h2>
      <p>查看双网关、工作节点、事件副本和备份状态。展开访问日志，点击 TraceID 查看对应链路。</p>
      <div className={css.links}>
        <a target="_blank" rel="noreferrer" href={localEndpoint("06")+"/d/nexus-ops"}>统一运维看板 ↗</a>
        <a target="_blank" rel="noreferrer" href={localEndpoint("06")+"/d/nexus-job-pool"}>数据库连接池 ↗</a>
      </div>
    </section>}
    <section>
      <h2>故障排查</h2>
      <p>从请求记录查看上游状态、排队及响应头耗时。短窗口告警覆盖整个网关，可能与项目全天状态不同。</p>
      <div className={css.links}>
        <a href="#/usage">请求记录 →</a>
        {data.admin && <>
          <a target="_blank" rel="noreferrer" href={localEndpoint("05")+"/alerts"}>Prometheus 告警 ↗</a>
          <a target="_blank" rel="noreferrer" href={localEndpoint("06")+"/d/nexus"}>Grafana 看板 ↗</a>
          <a target="_blank" rel="noreferrer" href={localEndpoint("15")+"/"}>Jaeger 链路 ↗</a>
        </>}
      </div>
    </section>
  </>;
}

export function Insights({base,auth,path,live}:{live:boolean;base:string;auth:string;path:string}){
  const [days,setDays]=useState(7);
  const [selected,select]=useState("");
  const [busy,setBusy]=useState(false);
  const {message}=App.useApp();
  const headers={Authorization:auth,"X-Nexus":"console"};
  const q=useQuery({queryKey:["insights",base,days],refetchInterval:15000,
    queryFn:async ({signal})=>(await axios.get<Data>(base+"/insights",{params:{days},signal,headers,timeout:6000})).data});
  const vector=useQuery({queryKey:["vector",base],enabled:path==="/cost",refetchInterval:15000,
    queryFn:async ({signal})=>(await axios.get(base+"/vectors",{signal,headers,timeout:4000})).data});
  async function evaluate(){
    setBusy(true);
    try{
      const res=await axios.post(base+"/evaluate",{},{headers,timeout:9000});
      select(res.data.id);
      await q.refetch();
      message.success("模拟评测已完成");
    }catch{message.error("评测未完成，请检查模拟引擎和并发任务");}
    finally{setBusy(false);}
  }
  if(q.isError)return <Alert type="error" message="分析数据暂不可用" action={<Button onClick={()=>q.refetch()}>重试</Button>}/>;
  if(!q.data)return <Spin/>;
  const data=q.data;
  if(path==="/cost")return <><CostView data={data} days={days} change={setDays}/>
    <section><h2>向量缓存 · 独立计量</h2>
    {vector.data?<><p>{vector.data.model} · {vector.data.online?"允许在线嵌入":"仅本地向量"} · 今日 {vector.data.tokens} Token · {usd(vector.data.nano/1e9)} · 待确认 {vector.data.reserved} Token</p>
      <p>{vector.data.policy?"阈值 "+vector.data.policy.cutoff+" · 留出集命中 "+vector.data.policy.holdout.Hits+" / "+vector.data.policy.holdout.Pairs+" · 误命中 "+vector.data.policy.holdout.FalseHits:"未校准，回退到普通缓存"}</p>
      <p>按 UTC 日单独限制 20,000 Token，不计入上方聊天费用。公开校准语料单独记账。</p></>:vector.isError?"向量服务暂不可用":"读取中…"}
    </section></>;
  if(path==="/health")return <Health data={data} base={base} auth={auth}/>;
  const runs=Array.from(new Set(data.samples.filter(s=>!live||s.dataset==="infra-holdout-v1"||s.dataset==="openai-ok-v1").map(s=>s.run_id)));
  const id=runs.includes(selected)?selected:runs[0];
  const rows=data.samples.filter(s=>s.run_id===id);
  const paper=rows[0]?.dataset==="infra-holdout-v1";
  const real=paper||rows[0]?.dataset==="openai-ok-v1";
  const grades=rows.map(s=>s.details?JSON.parse(s.details) as {valid:boolean;scores:boolean[]}:null);
  const topics=["乘法","质数","集合传递","量词逻辑","进制转换","子集数量","抛币概率","小数比较","HTTP 状态","缓存新鲜度","幂等语义","租约过期"];

  return <>
    <section>
      <h2>评测任务 {!live && data.admin && <Button type="primary" loading={busy} onClick={evaluate}>运行模拟评测</Button>}</h2>
      {live ? <p>仅显示 OpenAI 的真实调用记录。按请求编号核对模型、费用和评分。</p> : <p>模拟评测对比同一引擎的两个输出上限，每组 3 条合成样本，不使用 OpenAI 额度。</p>}
      {!id ? <Empty description="暂无评测记录"/> :
        <Select aria-label="选择评测记录" style={{width:"100%"}} value={id} onChange={select} options={runs.map(run=>{
          const row=data.samples.find(s=>s.run_id===run)!;
          return {value:run,label:row.dataset+" · "+new Date(row.created).toLocaleString("zh-CN")+" · "+run.slice(0,6)};
        })}/>}
    </section>
    {paper && <section>
      <h2>独立判断题 · 质量与成本 <Tag>12 题</Tag></h2>
      <p>每个模型一次普通请求，格式不合格时不判断内容。费用和耗时取自实际账本。单次小样本仅用于回归。</p>
      <div className={css.compare}>
       {rows.map((s,i)=>{
         const score=grades[i]?.scores.filter(Boolean).length??0;
         return <div key={s.variant}><b>{s.variant}</b><strong>{grades[i]?.valid?score+" / 12 · "+Math.round(score/12*100)+"%":"格式不合格 · 无法判分"}</strong>
          <small>{grades[i]?.valid?"格式通过":"内容无法判分"} · {s.duration_ms} ms · {usd(s.estimated_usd)}</small>
          <small>每答对一题 {score&&s.estimated_usd!=null?usd(s.estimated_usd/score):"—"}</small>
          <small style={{overflowWrap:"anywhere"}}>请求 {s.request_id}</small></div>
       })}
      </div>
      <Table className={css.paper} pagination={false} size="small" rowKey="title" dataSource={topics.map((title,n)=>({title,n}))}
        columns={[{title:"题目",dataIndex:"title"},...rows.map((s,i)=>({title:s.variant,render:(_:unknown,row:{n:number})=>!grades[i]?.valid?<Tag>无法判分</Tag>:grades[i]?.scores[row.n]?<Tag color="green">正确</Tag>:<Tag color="orange">未通过</Tag>}))]}/>
    </section>}
    {!!id && !paper && <section>
      <h2>{real?"OpenAI 固定短句":"输出长度对照"}<Tag>{rows[0].dataset}</Tag></h2>
      <p>{real?"两种模型各一条，分别为普通与流式请求。仅验证完整回复 OK，无法据此比较模型质量。":"短输出可能遗漏名称或句末标点。下表按同一套规则逐项核对。"}</p>
      <div className={css.compare}>
        {Array.from(new Set(rows.map(s=>s.variant))).map(name=>{
          const group=rows.filter(s=>s.variant===name);
          return <div key={name}><b>{name}</b><strong>{group.filter(s=>s.passed).length} / {group.length} 通过</strong>
            <small>平均 {Math.round(group.reduce((a,s)=>a+s.duration_ms,0)/group.length)} ms {real && " · "+usd(group[0].estimated_usd)}</small></div>;
        })}
      </div>
      <Table<Sample> scroll={{x:590}} rowKey={s=>s.variant+s.title} pagination={false} dataSource={rows}
        columns={[{title:"模型 / 上限",dataIndex:"variant"},{title:"评分项",dataIndex:"title"},
          {title:"结果",render:(_,s)=><Tag color={s.passed?"green":"orange"}>{s.passed?"通过":"未通过"}</Tag>},
          {title:"耗时 ms",dataIndex:"duration_ms"}]}
        expandable={real?{expandedRowRender:s=><span>版本 v{s.revision} · 请求 {s.request_id}</span>}:undefined}/>
    </section>}
  </>;
}
