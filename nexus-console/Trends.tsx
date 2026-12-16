import { useState } from "react";
import { Alert, Button, Segmented, Spin, Tag } from "antd";
import { useQuery } from "@tanstack/react-query";
import axios from "axios";
import { Link } from "react-router-dom";
import { forecast } from "./Economics";

type Row = {
  kind: "total" | "hour" | "model" | "source" | "status" | "reason";
  label: string; calls: number; errors: number; success: number; hits: number; p95: number | null; p50?:number; p99?:number;
};
type Cost = { day: string; calls: number; usd?: number; unresolved: number; pending: number };
type Efficiency = { calls:number; classified:number; reused:number; disputed:number; quarantined:number;
  saved:number; embedding:number; unknown_embedding:number; economy:number; performance:number };
const windows:Record<number,string>={15:"15 分钟",60:"1 小时",1440:"24 小时",10080:"7 天",43200:"30 天"};
type Discount={model:string;calls:number;missing:number;tokens?:number;discount?:number;usd?:number};
type Trends = { previous:number;discounts:Discount[]; efficiency:Efficiency; sampled: string; traffic: Row[]; expenses: Cost[] };
const time = (ms: number) => new Date(ms).toLocaleTimeString("zh-CN", {
  timeZone: "Asia/Shanghai", hour12: false, hour: "2-digit", minute: "2-digit",
});
const ratio = (n: number, total: number) => total ? (100*n/total).toFixed(2)+"%" : "—";
const money = (v?: number) => v == null ? "—" : "$"+Number(v).toFixed(6);
const labels: Record<string,string> = {
  fixed:"固定路由", shadow_quality:"质量优先 · 观察", shadow_economy:"经济优先 · 观察",
  quality:"质量优先", economy:"经济优先", complex:"复杂任务", price:"单价保护",
  latency:"延迟保护", pressure:"负载保护", prefer_quality:"质量偏好", prefer_latency:"延迟偏好",
  generation:"模型生成", memory:"内存缓存", redis:"Redis 缓存", pgvector:"向量缓存",
  rejected:"请求拒绝", merged:"合并请求", no_evidence:"缺少评测", unsupported_pair:"模型不匹配",
};
const metrics = { calls:"请求量", errors:"错误量", hits:"缓存命中", p95:"P95 耗时" };

function History({ data, minutes }: { data: Trends; minutes:number }) {
  const tick=(ms:number)=>minutes>1440 ? new Date(ms).toLocaleDateString("zh-CN",{timeZone:"Asia/Shanghai",month:"numeric",day:"numeric"})+" "+time(ms)
    :minutes===15 ? new Date(ms).toLocaleTimeString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false}) :time(ms);
  const step=minutes*60000/24;
  const [metric, choose] = useState<keyof typeof metrics>("calls");
  const [selected, select] = useState<number | null>(null);
  const rows = data.traffic;
  const total = rows.find(r => r.kind === "total")!;
  const end = Date.parse(data.sampled);
  const hours = Array.from({length:24}, (_, i) => {
    const age = 23-i;
    const r = rows.find(x => x.kind==="hour" && +x.label===age);
    const value = r?.[metric] ?? (metric==="p95" ? null : 0);
    return { r, value, from:tick(end-(age+1)*step), to:tick(end-age*step) };
  });
  const peak = Math.max(...hours.map(h=>h.value ?? 0));
  const index = selected ?? (peak ? hours.findIndex(h=>h.value===peak) : 23);
  const active = hours[index];
  const fmt = (n: number | null) => n==null ? "—" : n.toLocaleString()+(metric==="p95" ? " ms" : "");
  return <section className="history-panel">
    <div className="line">
      <h2>近 {windows[minutes]} · 流量趋势</h2>
      <Segmented options={Object.entries(metrics).map(([value,label])=>({value,label}))}
        value={metric} onChange={v=>{choose(v as keyof typeof metrics); select(null);}}/>
    </div>
    <div className="trend-summary">
      <span>请求 <b>{total.calls.toLocaleString()}</b></span>
      <span>较前一窗口 <b>{data.previous ? ((total.calls/data.previous-1)*100).toFixed(1)+"%" : "—"}</b>（前期 {data.previous} 次）</span>
      <span>成功率 <b>{ratio(total.success,total.calls)}</b></span>
      <span>HTTP 4xx / 5xx <b>{total.errors}</b></span>
      <span>命中 <b>{total.hits}</b></span>
      <span>成功 P50 / P95 / P99 <b>{total.p95==null?"—":[total.p50,total.p95,total.p99].join(" / ")+" ms"}</b></span>
    </div>
    <div>
      <div className="line">
        <span>{selected==null && peak>0 ? "峰值时段" : "选中时段"}　{active.from} – {active.to}</span>
        <b>{metrics[metric]}　{fmt(active.value)}</b>
      </div>
      <div className={"hour-bars "+metric} role="group" aria-label={minutes===1440?"每小时指标":"分时指标"}>
        {hours.map((h,i)=><button key={i} type="button" aria-pressed={i===index}
          aria-label={h.from+" 至 "+h.to+" "+metrics[metric]+" "+fmt(h.value)}
          title={h.from+" – "+h.to+" · "+fmt(h.value)}
          onClick={()=>select(i)}>
          <span style={{height:h.value ? Math.max(2,100*h.value/peak)+"%" : "0%"}}/>
        </button>)}
      </div>
      <div className="trend-axis">{[0,6,12,18,24].map(i=><span key={i}>{i===24 ? hours[23].to : hours[i].from}</span>)}</div>
    </div>
    <small>{total.calls ? "点击柱形查看该时段数据。" : "窗口内暂无决策记录。"}北京时间，窗口均分为 24 组。错误量含限流和鉴权失败，P95 仅统计成功请求。</small>
  </section>;
}

function Distribution({ rows, kind, title }: { rows: Row[]; kind: Row["kind"]; title: string }) {
  const items = rows.filter(r=>r.kind===kind);
  const total = items.reduce((n,r)=>n+r.calls,0);
  return <div className="distribution">
    <h3>{title}</h3>
    {!items.length && <small>暂无记录</small>}
    {items.map(r=><div key={r.label}>
      <div className="line"><span>{labels[r.label] ?? r.label}</span>
        <span>{r.calls.toLocaleString()} · {ratio(r.calls,total)}</span></div>
      <div className="share-track"><div style={{width:100*r.calls/total+"%"}}
        className={kind==="status" && +r.label>=400 ? "warn" : ""}/></div>
    </div>)}
  </div>;
}

function EfficiencyPanel({e}:{e:Efficiency}) {
  return <section className="spending">
    <div className="line"><h2>缓存与路由收益 · 近 24 小时</h2><Link to="/cache">当前项目缓存</Link></div>
    <div className="runtime-nodes">
      <article>意图识别覆盖率<b>{ratio(e.classified,e.calls)}</b>已识别 {e.classified} 次</article>
      <article>已识别意图复用率<b>{ratio(e.reused,e.classified)}</b>复用 {e.reused} 次</article>
      <article>已计价缓存净节省<b>{money(e.saved-e.embedding)}</b>嵌入成本 {money(e.embedding)}</article>
      <article>经济或单价路由<b>{e.economy} 次</b>延迟或负载调节 {e.performance} 次</article>
    </div>
    <small>标错 {e.disputed} 次 · 隔离 {e.quarantined} 次 · 嵌入费用待核 {e.unknown_embedding} 次。净节省为复用时估算的生成费用减去已记录的嵌入费用，未计基础设施开销。</small>
  </section>;
}

function Spending({ data }: { data: Trends }) {
  const amount=data.expenses.find(r=>r.day==="rolling");
  const days=data.expenses.filter(r=>r.day!=="rolling");
  const prediction=forecast(days,new Date(data.sampled));
  const complete=days.filter(r=>r.day<new Date(data.sampled).toISOString().slice(0,10) && r.usd!=null && !r.unresolved);
  return <section className="spending">
    <div className="line"><h2>生成费用 · 全部项目</h2><Link to="/forecast">当前项目费用预测</Link></div>
    <div className="runtime-nodes">
      <article>近 24 小时已估费用<b>{money(amount?.usd)}</b>生成账目 {amount?.calls ?? 0} 笔</article>
      <article>待核价<b>{amount?.unresolved ?? 0} 笔</b>待核预留 {money(amount?.pending)}</article>
      <article>未来七日预估<b>{money(prediction?.next)}</b>
        {prediction ? "按七日均值外推" : "近七个完整 UTC 日可用 "+complete.length+" 天"}</article>
    </div>
    {prediction?.spike && <Alert type="warning" message="昨日生成费用超过此前六日均值两倍"/>}
    <small>仅含 OpenAI 生成账目，未计嵌入费用。待核价预留单列。任一天缺记录或有待核项时暂停预测。</small>
  </section>;
}

export default function TrendsPanel({ base, auth }: { base:string; auth:string }) {
  const [minutes,setMinutes]=useState(1440);
  const q=useQuery({
    queryKey:["cockpit-trends",base,minutes],refetchInterval:60000,refetchOnWindowFocus:false,
    // 只对幂等读取的瞬时故障重试一次，权限拒绝立即生效。
    retry:(attempt,error)=>attempt<1 && axios.isAxiosError(error) &&
      (!error.response || error.response.status>=500),
    queryFn:async ({signal})=>(await axios.get<Trends>(base+"/governance/trends"+(minutes===1440?"":"?minutes="+minutes),{
      headers:{Authorization:auth,"X-Nexus":"console"},signal,timeout:6000,
    })).data,
  });
  const d=q.data;
  const refresh=<Button size="small" loading={q.isFetching} onClick={()=>q.refetch()}>刷新分析</Button>;
  const picker=<label>流量与模型窗口　<select className="ops-input" aria-label="分析窗口" value={minutes} onChange={e=>setMinutes(+e.target.value)}>
    {Object.entries(windows).map(([n,v])=><option key={n} value={n}>近 {v}</option>)}</select></label>;
  if(q.isError) return <>{picker}<Alert type="warning" message="历史分析暂不可用" action={refresh}/></>;
  if(!d) return <Spin/>;
  const priced=d.discounts?.filter(r=>r.discount!=null)??[];
  return <>
    <div className="line trend-stamp"><span>全局分析 · 每分钟更新 · 北京时间 {time(Date.parse(d.sampled))}</span>{picker}{refresh}</div>
    <History key={minutes} data={d} minutes={minutes}/>
    <section>
      <div className="line"><h2>模型表现 · 近 {windows[minutes]}</h2><Link to="/routing">当前项目路由</Link></div>
      <div className="runtime-nodes model-cards">
        {d.traffic.filter(r=>r.kind==="model").map(r=><article key={r.label}>
          <div className="line"><b>{r.label}</b><Tag color={r.errors?"orange":"green"}>{r.errors} 次错误</Tag></div>
          <span>{r.calls.toLocaleString()} 次请求　成功率 {ratio(r.success,r.calls)}</span>
          <span>成功 P95 {r.p95==null?"—":r.p95+" ms"}　命中 {r.hits} 次</span>
        </article>)}
      </div>
      <div className="breakdowns">{(["status","source","reason"] as const).map((kind,i)=>
        <Distribution key={kind} rows={d.traffic} kind={kind} title={["HTTP 状态","响应来源","路由决策"][i]}/>)}</div>
    </section>
    <EfficiencyPanel e={d.efficiency}/>
    <section><h2>供应商前缀缓存折扣 · 近 24 小时</h2>
      {!!priced.length&&<div className="trend-summary"><span>已知折扣合计 <b>{money(priced.reduce((n,r)=>n+Number(r.discount),0))}</b></span>
        <span>已计价前缀复用 <b>{priced.reduce((n,r)=>n+Number(r.tokens??0),0).toLocaleString()} Token</b></span></div>}
      {!d.discounts?.length?"暂无 OpenAI 用量记录":d.discounts.map(r=><div className="ops-row" key={r.model}>
        <b>{r.model} · {r.calls} 笔</b><span>折后估算 {money(r.usd)} · 缓存 {r.tokens?.toLocaleString()??"—"} Token · 折扣 {money(r.discount)} · 待核 {r.missing} 笔</span>
      </div>)}
      <small>按已记录缓存输入量乘以标准价与缓存价之差计算。折扣已体现在生成费用估算中，不能重复扣减。最终金额以账单为准。</small>
    </section>
    <Spending data={d}/>
  </>;
}
