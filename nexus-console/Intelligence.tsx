import {useState} from "react";
import {useQuery} from "@tanstack/react-query";
import axios from "axios";
import {Alert,Button,Spin} from "antd";
import {Link} from "react-router-dom";

type Metric={kind:string;slot?:string;model:string;period?:number;calls:number;errors:number;faults:number;hits:number;p95?:number;tokens?:number;usd?:number;priced_tokens?:number;missing:number};
type Snapshot={now:string;rows:Metric[];quality:{model:string;total:number;accuracy?:number;category:string}[];rollbacks:{revision:number;state:string;samples:number;failures:number}[]};
const money=(n?:number)=>n==null?"未计价":"$"+Number(n).toFixed(6);
const date=(t:number)=>new Date(t+8*3600000).toISOString().slice(0,10);
const examples=["今天为什么费用上涨","哪个模型最慢","回退恢复了吗","错误预算还剩多少","缓存命中如何","Token 用量"];
const total=(rows:Metric[],key:keyof Metric)=>rows.reduce((s,r)=>s+Number(r[key]??0),0);

// 只解析有限的指标意图。问句不进网络、日志、浏览器历史或缓存键。
function answer(question:string,d:Snapshot,models:Metric[],target:number):[string,string]{
 const calls=total(models,"calls"),errors=total(models,"faults");
 const range="近 7 个自然日，";
 if(/回退|回滚|恢复|故障/.test(question)){
  const r=d.rollbacks[0];
  return [!r?"本项目无自动回退记录。":"最近自动回退到 v"+r.revision+"，已取 "+r.samples+" 个终态，失败 "+r.failures+" 次。"+(r.state==="RECOVERED"?"最近五个终态均成功。":r.state==="VERIFYING"?"样本不足，等待实际流量验证。":"仍有失败，请核查回退版本与上游错误，暂缓扩大流量。"),"/recovery"];
 }
 if(/费用|成本|花费|价格/.test(question)){
  const days=d.rows.filter(r=>r.kind==="day");
  const part=(i:number)=>days.filter(r=>r.period===i);
  const today=part(0),prior=part(1);
  if(!today.some(r=>r.usd!=null)||!prior.some(r=>r.usd!=null))return ["今天或昨天同时段缺少已计价请求，无法判断费用涨跌。","/monthly"];
  const change=(m?:string)=>total(today.filter(r=>!m||r.model===m),"usd")-total(prior.filter(r=>!m||r.model===m),"usd");
  const diff=change();
  const top=models.map(r=>({model:r.model,delta:change(r.model)})).sort((a,b)=>diff>=0?b.delta-a.delta:a.delta-b.delta)[0];
  return ["今日已知费用 "+money(total(today,"usd"))+"，较昨日同时段"+(diff>0?"增加 ":diff<0?"减少 ":"持平 ")+money(Math.abs(diff))+"。"+(diff?"变动贡献最大的模型为 "+top.model+"（"+money(top.delta)+"）。":"")+"两段合计待核 "+total(days,"missing")+" 笔。","/monthly"];
 }
 if(!calls)return ["本项目最近七个自然日暂无决策记录，无法评估。","/patrol"];
 if(/慢|延迟|耗时|速度|p95/i.test(question)){
  const m=models.filter(r=>r.p95!=null).sort((a,b)=>b.p95!-a.p95!)[0];
  return [m?range+m.model+" 的成功请求 P95 最高，为 "+m.p95+" ms。建议先核对排队与上游等待。":"没有成功请求的计时记录。","/latency"];
 }
 if(/预算|可用|失败|错误|slo/i.test(question)){
  const remaining=calls*(1-target/100)-errors;
  return [range+calls+" 次决策中有 "+errors+" 次 5xx。按 "+target+"% 目标，"+(remaining<0?"已超出 "+Math.ceil(-remaining)+" 次，建议暂缓发布。":"当前还可容纳 "+Math.floor(remaining)+" 次错误。")+"仅以记录的请求为分母，未覆盖入口不可达时段。","/diagnosis"];
 }
 if(/缓存|命中/.test(question))return [range+"复用 "+total(models,"hits")+" 次，占全部 "+calls+" 次请求的 "+(100*total(models,"hits")/calls).toFixed(1)+"%。","/lab-routing"];
 if(/token|用量|消耗/i.test(question))return [range+(models.some(r=>r.tokens!=null)?"已记录 "+total(models,"tokens").toLocaleString()+" Token。":"没有可用计量。"),"/monthly"];
 return ["暂不支持这个问题，可以从以上六类指标中选择。","/patrol"];
}

function Heatmap({d}:{d:Snapshot}){
 const [slot,pick]=useState("");
 const slots=new Map(d.rows.filter(r=>r.kind==="hour").map(r=>[r.slot,r]));
 const peak=Math.max(1,...Array.from(slots.values(),r=>Number(r.tokens??0)));
 const active=slots.get(slot);
 const now=Date.parse(d.now);
 return <div className="usage-map"><h3>Token 用量 · 北京时间</h3>
  <div className="heat-week">
   <div><span>时段</span>{Array.from({length:24},(_,i)=><small key={i}>{i%4===0?i:""}</small>)}</div>
   {Array.from({length:7},(_,i)=>{
    const day=date(now-(6-i)*86400000);
    return <div key={day}><span>{day.slice(5)}</span>{Array.from({length:24},(_,h)=>{
     const id=day+" "+String(h).padStart(2,"0"),r=slots.get(id);
     const title=id+" 时 · "+(r?.tokens==null?"无计量":r.tokens.toLocaleString()+" Token");
     return <button key={h} title={title} aria-label={title} aria-pressed={slot===id} onClick={()=>pick(id)}
      style={{background:r?.tokens==null?undefined:"rgba(12,153,142,"+(.2+.8*Math.sqrt(r.tokens/peak))+")"}}/>;
    })}</div>;
   })}
  </div>
  <p aria-live="polite">{slot?slot+" 时 · "+(active?active.calls+" 次请求 · "+(active.tokens?.toLocaleString()??"未计量")+" Token · "+money(active.usd):"没有记录"):"选择小时查看请求和已知费用。灰色表示没有 Token 计量，颜色越深用量越高。"}</p>
 </div>;
}

function Radar({d,models}:{d:Snapshot;models:Metric[]}){
 const [name,select]=useState("");
 const m=models.find(r=>r.model===name)??models[0];
 if(!m)return <p>缺少模型数据</p>;
 const scores=d.quality.filter(q=>q.model===m.model&&q.accuracy!=null&&q.total>0);
 const count=scores.reduce((n,q)=>n+q.total,0);
 const accuracy=count?scores.reduce((n,q)=>n+q.accuracy!*q.total,0)/count:null;
 const price=(r:Metric)=>r.priced_tokens&&r.usd!=null?1000*r.usd/r.priced_tokens:null;
 const cost=price(m);
 const best=Math.min(...models.map(r=>price(r)??Infinity));
 const fastest=Math.min(...models.map(r=>r.p95??Infinity));
 const values=[accuracy,m.p95==null?null:100*(1+fastest)/(1+m.p95),100*(1-m.errors/m.calls),100*m.hits/m.calls,cost==null?null:cost===0?100:100*best/cost];
 const labels=["质量","速度","非错误率","复用率","经济性"];
 const point=(i:number,v:number)=>[145+v*Math.sin(2*Math.PI*i/5),110-v*Math.cos(2*Math.PI*i/5)];
 const shape=(v:number)=>labels.map((_,i)=>point(i,v).join(",")).join(" ");
 return <div><label>模型表现　<select aria-label="雷达模型" value={m.model} onChange={e=>select(e.target.value)}>{models.map(r=><option key={r.model}>{r.model}</option>)}</select></label>
 <svg className="model-radar" viewBox="0 0 290 216" role="img" aria-label="模型指标雷达">
  {[20,40,60,80].map(n=><polygon key={n} points={shape(n)} fill="none" stroke="currentColor" opacity=".18"/>)}
  {values.every(v=>v!=null)&&<polygon points={values.map((v,i)=>point(i,v!*.8).join(",")).join(" ")} fill="#0aa79933" stroke="#009e91" strokeWidth="2"/>}
  {values.map((v,i)=>{const [x,y]=point(i,80),[a,b]=point(i,104),[cx,cy]=point(i,(v??0)*.8);return <g key={i}>
   <path d={`M145 110 L${x} ${y}`} stroke="currentColor" opacity=".22"/>
   {v!=null&&<circle cx={cx} cy={cy} r="4" fill="#0aa799"/>}
   <text x={a} y={b+6} fontSize="11" textAnchor="middle" fill="currentColor">{labels[i]} {v==null?"—":v.toFixed(1)}</text></g>})}
 </svg>
 <small>{m.calls} 次 · P95 {m.p95??"—"} ms · 每千已计价 Token {money(cost??undefined)}</small>
 <details><summary>指标口径</summary>质量按各分类最近一次评测的样本数加权。速度按最快成功 P95 与本模型之比（各加 1 ms），经济性按最低千 Token 费用与本模型之比。各轴满分 100，缺测不连线。</details></div>;
}

export function Intelligence({base,auth}:{base:string;auth:string}){
 const q=useQuery<Snapshot>({queryKey:["project-insights",base],refetchInterval:60000,retry:1,
  queryFn:async({signal})=>(await axios.get(base+"/suite/insights",{signal,timeout:7500,headers:{Authorization:auth,"X-Nexus":"console"}})).data});
 const [text,edit]=useState(""),[question,ask]=useState(examples[2]),[target,set]=useState(99.9);
 if(q.isError)return <Alert type="warning" message="项目分析暂不可用"/>;
 if(!q.data)return <Spin/>;
 const d=q.data,models=d.rows.filter(r=>r.kind==="model").sort((a,b)=>b.calls-a.calls);
 const [result,path]=answer(question,d,models,target);
 return <section className="ops-intelligence">
  <div className="line"><h2>运维助手 · 当前项目</h2><small>本地规则问答 · 最近七个自然日 · 北京时间</small></div>
  <form onSubmit={e=>{e.preventDefault();if(text.trim())ask(text.trim())}}>
   <input aria-label="运维问题" maxLength={120} placeholder="例如，哪个模型最慢？" value={text} onChange={e=>edit(e.target.value)}/>
   <Button type="primary" htmlType="submit">查询</Button>
  </form>
  <div className="question-list">{examples.map(ex=><Button key={ex} size="small" onClick={()=>{edit(ex);ask(ex)}}>{ex}</Button>)}</div>
  <div className="insight-result" aria-live="polite"><b>{question}</b><p>{result} <Link to={path}>查看明细 →</Link></p>
   <label>请求可用性目标　<select aria-label="模拟可用性目标" value={target} onChange={e=>{set(+e.target.value);ask(examples[3])}}>{[99,99.9,99.95,99.99].map(v=><option key={v} value={v}>{v}%</option>)}</select>　仅用于模拟</label></div>
  <div className="insight-charts"><Heatmap d={d}/><Radar d={d} models={models}/></div>
 </section>;
}
