import {useEffect,useState,type ReactNode} from "react";
import {Alert,Button,Popconfirm,Spin,Tag,App} from "antd";
import {Link} from "react-router-dom";
import axios from "axios";
import {useQuery,useMutation,useQueryClient} from "@tanstack/react-query";
import {forecast} from "./Economics";

type Context={base:string;auth:string};
type Row=Record<string,any>;
const usd=(n?:number)=>n==null?"—":"$"+Number(n).toFixed(6);
const fmt=(n?:number)=>n==null?"—":Number(n).toLocaleString("zh-CN");
const when=(s:string)=>new Date(s).toLocaleString("zh-CN",{hour12:false,timeZone:"Asia/Shanghai"});
const headers=(auth:string)=>({Authorization:auth,"X-Nexus":"console"});
const sum=(rows:Row[],k:string)=>rows.reduce((n,r)=>n+Number(r[k]??0),0);
function download(data:unknown,name:string){
 const link=document.createElement("a");
 link.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));
 link.download=name+".json";link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}
function useSuite({base,auth}:Context,path:string,interval=60000){
 return useQuery({queryKey:["suite",base,path],refetchInterval:interval,retry:1,
   queryFn:async({signal})=>(await axios.get(base+"/suite/"+path,{headers:headers(auth),signal,timeout:8500})).data});
}
function Grid({columns,rows}:{columns:string[];rows:ReactNode[][]}){
 if(!rows.length)return <small>当前范围内暂无记录。</small>;
 return <div className="suite-grid" tabIndex={0}><table><thead><tr>{columns.map(c=><th key={c}>{c}</th>)}</tr></thead>
 <tbody>{rows.map((row,i)=><tr key={i}>{row.map((v,j)=><td key={j}>{v??"—"}</td>)}</tr>)}</tbody></table></div>;
}
const groups=["流量趋势","实时拓扑与排行","历史回放","近期请求","资源与连接池","运维助手与用量"];
type Layout={order:number[];hidden:number[]};
const defaults=()=>({order:[0,1,5,2,3,4],hidden:[]});
function restore(key:string):Layout{
 try{
  const v=JSON.parse(localStorage.getItem(key)??"{}");
  if(Array.isArray(v.order)&&v.order.slice().sort().join()==="0,1,2,3,4")v.order.push(5);
  if(Array.isArray(v.order)&&v.order.slice().sort().join()===defaults().order.sort().join()&&
    v.order.every(Number.isInteger)&&Array.isArray(v.hidden)&&v.order.some((i:number)=>!v.hidden.includes(i)))return v;
 }catch{}
 return defaults();
}
export function Deck({base,panels}:{base:string;panels:ReactNode[]}){
 const key="nexus.layout."+base;
 const [layout,set]=useState<Layout>(()=>restore(key));
 const [rotation,rotate]=useState(0);
 const [index,select]=useState(0);
 const visible=layout.order.filter(i=>!layout.hidden.includes(i));
 const current=visible[index%visible.length];
 useEffect(()=>{
  if(!rotation)return;
  const id=setInterval(()=>select(i=>i+1),rotation*1000);
  return ()=>clearInterval(id);
 },[rotation]);
 function save(v:Layout){set(v);select(0);try{localStorage.setItem(key,JSON.stringify(v));}catch{}}
 return <>
  <div className="deck-tools">
   <details><summary>自定义驾驶舱</summary>
    {layout.order.map((i,n)=><div className="ops-row" key={i}>
     <label><input type="checkbox" checked={visible.includes(i)} disabled={visible.length===1&&visible.includes(i)}
      onChange={e=>save({...layout,hidden:e.target.checked?layout.hidden.filter(x=>x!==i):[...layout.hidden,i]})}/> {groups[i]}</label>
     <Button size="small" disabled={!n} onClick={()=>{const order=layout.order.slice();order.splice(n,1);order.splice(n-1,0,i);save({...layout,order});}}>上移</Button>
    </div>)}
    <Button size="small" onClick={()=>save(defaults())}>恢复默认布局</Button>
   </details>
   {rotation>0&&<Button size="small" onClick={()=>select(i=>i+1)}>{groups[current]} · 下一屏</Button>}
   <label>自动轮播　<select aria-label="大屏轮播" value={rotation} onChange={e=>{select(0);rotate(+e.target.value);}}>
    <option value={0}>关闭</option>{[10,30,60].map(x=><option key={x} value={x}>{x} 秒</option>)}</select></label>
  </div>
  {layout.order.map(i=>{const show=rotation?current===i:visible.includes(i);
    return (show||i===4)?<div key={i} hidden={!show} className="deck-panel">{panels[i]}</div>:null;})}
 </>;
}

export function Board(props:Context){
 const q=useSuite(props,"board",15000);
 const [sort,by]=useState("calls");
 if(q.isError)return <Alert type="warning" message="跨项目指标暂不可用"/>;
 if(!q.data)return <Spin/>;
 const rows:Row[]=q.data;
 const total=rows.find(r=>r.kind==="total")!;
 const items=(kind:string)=>rows.filter(r=>r.kind===kind).sort((a,b)=>sort==="p95"?(a.p95??Infinity)-(b.p95??Infinity):Number(b[sort])-Number(a[sort]));
 const rates=(r:Row)=>r.calls?((1-r.errors/r.calls)*100).toFixed(1)+"%":"—";
 return <section>
  <div className="line"><h2>实时调用拓扑 · 全部项目</h2><Tag>近 15 分钟 · 15 秒更新</Tag></div>
  <div className="traffic-map">
   <div><b>业务入口</b><strong>{fmt(total.calls)} 次</strong><small>错误 {total.errors} 次</small></div>
   <span>→</span>
   <div><b>网关决策</b>{items("node").map(r=><span key={r.label}>{r.label} · {r.calls} 次 · P95 {r.p95??"—"} ms</span>)}
    {!total.calls&&"暂无流量"}</div><span>→</span>
   <div><b>响应来源</b><strong>复用 {total.hits} 次</strong>其他 {total.calls-total.hits} 次</div>
  </div>
  <div className="trend-summary">
    <span>输入 Token <b>{fmt(total.inputs)}</b></span><span>输出 Token <b>{fmt(total.outputs)}</b></span>
    <span>近一分钟输出 <b>{total.recent==null?"—":(total.recent/60).toFixed(1)} Token/s</b></span>
  </div>
  <div className="line"><h3>模型与项目对比</h3><label>排序　<select aria-label="排行排序" value={sort} onChange={e=>by(e.target.value)}>
   <option value="calls">请求最多</option><option value="errors">错误最多</option><option value="p95">延迟最低</option><option value="usd">费用最高</option></select></label></div>
  {["model","project"].map(k=><Grid key={k} columns={[k==="model"?"模型":"项目编号","请求","流量占比","已知费用占比","非错误率","成功 P95 ms","命中","输入 / 输出","已知费用","待核"]}
    rows={items(k).map(r=>[r.label,r.calls,total.calls?(r.calls*100/total.calls).toFixed(1)+"%":"—",total.usd>0&&r.usd!=null?(r.usd*100/total.usd).toFixed(1)+"%":"—",rates(r),r.p95,r.hits,fmt(r.inputs)+" / "+fmt(r.outputs),usd(r.usd),r.missing])}/>)}
  <small>最近已上报决策按节点汇总，Token 和费用只含关联到用量明细的记录。空白不代表零费用。</small>
 </section>
}

function Waterfall({rows}:{rows:Row[]}){
 const [id,set]=useState("");
 const r=rows.find(x=>x.request===id)??rows[0];
 if(!r)return <small>暂无已上报的耗时明细。</small>;
 const phases=[["排队",r.queue_ms],["准入",r.admission_ms],["等待响应头",r.header_ms]] as const;
 const measured=phases.every(([,n])=>n!=null)&&r.duration_ms>0;
 const rest=r.duration_ms-phases.reduce((n,[,v])=>n+Number(v??0),0);
 return <>
  <label>请求耗时分解　<select aria-label="选择请求" value={r.request} onChange={e=>set(e.target.value)}>
   {rows.map(x=><option key={x.request} value={x.request}>{when(x.created)} · {x.model} · {x.request.slice(0,8)}</option>)}</select></label>
  <div>总耗时 {r.duration_ms??"—"} ms　首 Token {r.first_ms??"—"} ms　{r.outcome}</div>
  {measured&&rest>=0?<div className="waterfall">{[...phases,["其他",rest] as const].map(([label,v],i)=><div key={label}>
    <span>{label} · {v} ms</span><div><i style={{marginLeft:100*phases.slice(0,i).reduce((a,[,n])=>a+n,0)/r.duration_ms+"%",width:100*v/r.duration_ms+"%"}}/></div></div>)}</div>:
   <small>分段缺测或计时范围不一致，无法推断剩余耗时。排队 {r.queue_ms??"—"} ms · 准入 {r.admission_ms??"—"} ms · 等待响应头 {r.header_ms??"—"} ms</small>}
  <small>按已测耗时顺序排列，鉴权没有独立采样。首 Token 与等待阶段可能重叠，不重复相加。</small>
 </>;
}

export function Replay(props:Context){
 const q=useSuite(props,"history");
 const [selected,seek]=useState<string>();
 const [playing,play]=useState(false);
 const rows:Row[]=q.data?.timeline??[];
 const index=selected?Math.max(0,rows.findIndex(r=>r.bucket===selected)):rows.length-1;
 const r=rows[index];
 useEffect(()=>{
  if(!playing)return;
  const id=setTimeout(()=>{if(index+1<rows.length)seek(rows[index+1].bucket);else play(false);},1600);
  return ()=>clearTimeout(id);
 },[playing,index,rows]);
 if(q.isError)return <Alert type="warning" message="回放数据暂不可用"/>;
 if(!q.data)return <Spin/>;
 const changes=r?q.data.changes.filter((x:Row)=>Date.parse(x.created)>=Date.parse(r.bucket)&&Date.parse(x.created)<Date.parse(r.bucket)+300000):[];
 return <section>
  <div className="line"><h2>历史状态回放 · 当前项目</h2><Link to="/diagnosis">排查故障 →</Link></div>
  {r?<><div className="line"><b>{when(r.bucket)} 起 · 策略 v{r.policy}</b>
   <Button size="small" disabled={rows.length<2} onClick={()=>{if(!playing&&index===rows.length-1)seek(rows[0].bucket);play(!playing);}}>{playing?"暂停回放":"播放记录"}</Button></div>
   <input type="range" aria-label="回放时间" min={0} max={rows.length-1} value={index} onChange={e=>{play(false);seek(rows[+e.target.value].bucket);}}/>
   <div className="trend-summary"><span>请求 <b>{r.calls}</b></span><span>错误 <b>{r.errors}</b></span><span>命中 <b>{r.hits}</b></span>
    <span>P95 <b>{r.p95} ms</b></span><span>Token <b>{fmt(r.tokens)}</b></span><span>已知成本 <b>{usd(r.usd)}</b></span></div>
   <div>排队峰值 {r.queue??"—"} ms · 准入峰值 {r.admission??"—"} ms · 等待响应头峰值 {r.upstream??"—"} ms</div>
   {changes.map((c:Row)=><span key={c.version}>{when(c.created)} · {c.action} v{c.version}</span>)}
   <small>北京时间 · 近 24 小时每 5 分钟一组，只播放有记录的 {rows.length} 组。变更取最近 100 条，首尾可能为不完整时段。</small></>:"近 24 小时暂无决策样本。"}
  <h3>近期请求 · 独立明细</h3><Waterfall rows={q.data.traces}/>
 </section>
}

function action(r:Row){
 if(!r.calls)return "缺少网关决策，核对流量和采集";
 if(r.faults)return "核对上游和熔断记录";
 if(r.limited)return "核对配额和峰值并发";
 if(r.errors)return "按状态核对访问权限与请求格式";
 if(r.missing)return "补齐用量和账单";
 if(r.p95>3000)return "核对响应头等待和模型延迟";
 return "保持监测";
}
export function Daily(props:Context){
 const q=useSuite(props,"history");
 if(q.isError)return <Alert type="warning" message="日报暂不可用"/>;
 if(!q.data)return <Spin/>;
 const d:Row=q.data;
 const rows:Row[]=d.reports.slice(1).map((r:Row)=>({...r,advice:action(r)}));
 const timeline:Row[]=d.timeline;
 const last=timeline.at(-1);
 const recent=timeline.slice(-4,-1);
 const pressure=last&&recent.length===3&&Date.now()-Date.parse(last.bucket)<600000&&
  Date.parse(last.bucket)-Date.parse(recent[0].bucket)===900000&&recent.every((r,i)=>i===0||r.p95>recent[i-1].p95)&&last.p95>recent[2].p95;
 const events=timeline.filter(x=>x.errors>0);
 const reasons=events.map(r=>r.limited>=r.errors/2?"限流集中":r.faults>=r.errors/2?"服务端异常集中":"请求或权限异常集中");
 const advice=Array.from(new Set(reasons));
 return <section>
  <div className="line"><h2>自动巡检日报 · 当前项目</h2><Button onClick={()=>download(rows,"daily-inspection")}>导出 30 日巡检</Button></div>
  {pressure&&<Alert type="warning" message="最近四个连续时段 P95 递增，请提前排查容量与上游延迟"/>}
  <div className="trend-summary"><span>24 小时异常时段 <b>{events.length}</b></span><span>合并后线索 <b>{advice.length}</b></span></div>
  {advice.map(label=><div key={label}>{label} · {reasons.filter(x=>x===label).length} 个时段 · <Link to="/diagnosis">核对证据</Link></div>)}
  <Grid columns={["UTC 日","决策","错误","P95 ms","Token","已知生成费","待核","建议"]} rows={rows.slice(0,7).map(r=>
    [r.day,r.calls,r.errors,r.p95,fmt(r.tokens),usd(r.usd),r.missing,r.advice])}/>
  <small>按 UTC 日从已落库记录自动汇总。异常按每五分钟的主要错误类型归并，仅影响展示，不抑制告警通知。</small>
 </section>;
}

function deduplicate(prompt:string){
 const seen=new Set<string>();
 return prompt.split("\n").filter(line=>{
  if(!line.trim())return true;
  if(seen.has(line))return false;
  seen.add(line);return true;
 }).join("\n");
}
export function RoutingLab(props:Context){
 const q=useSuite(props,"history");
 const [gap,set]=useState(2);
 const [prompt,edit]=useState("");
 if(q.isError)return <Alert type="warning" message="评测分析暂不可用"/>;
 if(!q.data)return <Spin/>;
 const rows:Row[]=q.data.simulation;
 const drift:Row[]=q.data.drift;
 const proposed=(r:Row)=>r.gap!=null&&r.gap<=gap&&!["complex","shadow_complex","prefer_quality","shadow_prefer_quality"].includes(r.reason);
 const estimate=rows.reduce((s,r)=>s+Number(proposed(r)?r.economy:r.strong),0);
 const measured=rows.filter(r=>r.model==="gpt-4.1-mini"&&["economy","price"].includes(r.reason));
 const repeated=prompt.split(/\n/).filter(x=>x.trim());
 const chars=repeated.join("").length-Array.from(new Set(repeated)).join("").length;
 const drops=drift.filter(r=>r.delta!=null&&r.delta<=-5&&r.total===r.prior_total);
 return <>
 <section>
  <div className="line"><h2>路由离线模拟 · 近 30 天</h2><Link to="/routing">查看实际策略</Link></div>
  <label>允许质量差 {gap} 个百分点　<input aria-label="模拟质量差" type="range" min="0" max="20" value={gap} onChange={e=>set(+e.target.value)}/></label>
  <div className="runtime-nodes">
   <article>已计价成功样本<b>{fmt(sum(rows,"calls"))} 次</b>原始费用 {rows.length?usd(sum(rows,"actual")):"—"}</article>
   <article>统一标准价模拟<b>{rows.length?usd(estimate):"—"}</b>相对全量强模型 {rows.length?usd(sum(rows,"strong")-estimate):"—"}</article>
   <article>实际经济路由样本<b>{fmt(sum(measured,"calls"))} 次</b>同量标准价差 {measured.length?usd(sum(measured,"strong")-sum(measured,"standard")):"—"}</article>
  </div>
  <small>仅对两个 GPT-4.1 型号已计价生成样本按相同输入输出量重算。忽略前缀折扣，质量证据不足时模拟强模型。无法从历史重建全部实时限制，价差不作为已入账节省。</small>
  <Grid columns={["类别","实际模型","原因","次数","质量差","模拟模型","模拟费用"]} rows={rows.map(r=>[r.category,r.model,r.reason,r.calls,r.gap,proposed(r)?"mini":"4.1",usd(proposed(r)?r.economy:r.strong)])}/>
 </section>
 <section><h2>质量漂移与缓存校准</h2>
  {drops.length>0&&<Alert type="warning" message={drops.length+" 组同样本量评测下降至少 5 个百分点，请核对题库一致性"}/>}
  <Grid columns={["模型","分类","样本数","当前准确率 %","上轮 %","变化百分点"]} rows={drift.map(r=>[r.model,r.category,r.total,r.accuracy,r.previous,r.delta])}/>
  <small>按最近两轮同类记录比较。缺少上轮数据时不判断漂移，样本量不同需人工复核。</small>
  <Grid columns={["意图","请求","主题","命中","标错","反馈阈值下限"]} rows={q.data.tuning.map((r:Row)=>[r.cache_task,r.calls,r.topics,r.hits,r.rejected,r.floor==null?"—":Number(r.floor).toFixed(4)])}/>
  <small>30 天内误命中的最高相似度加 0.001 用于收紧阈值。阈值超过 1 时暂停该类相似复用。</small>
 </section>
 <section><h2>Prompt 冗余检查</h2>
  <textarea aria-label="本地检查提示词" rows={5} maxLength={32000} placeholder="粘贴脱敏提示词，正文只在当前页面分析" value={prompt} onChange={e=>edit(e.target.value)}/>
  <div>{chars? "发现重复行约 "+chars+" 个字符，建议合并相同指令。":"暂无重复非空行。"}
   {prompt.length>2000&&" 长上下文建议提取摘要，并将稳定的指令和示例移至前缀。"}
   {prompt&&!/输出|格式|JSON|返回/i.test(prompt)&&" 建议明确输出格式和长度上限。"}</div>
  {chars>0&&<details><summary>预览去重版本</summary>
   <p>仅保留完全相同的非空行的第一次出现。代码、示例与强调内容可能依赖重复，请对照后再使用。</p>
   <textarea readOnly rows={5} aria-label="去重预览" value={deduplicate(prompt)}/>
  </details>}
  <Button size="small" onClick={()=>edit("")}>清空正文</Button>
 </section>
 </>;
}

export function CostReport(props:Context){
 const current=new Date().toISOString().slice(0,7);
 const [month,select]=useState(current);
 const [kind,group]=useState("model");
 const q=useSuite(props,"cost?month="+month);
 const picker=<label>UTC 月份　<select aria-label="报表月份" value={month} onChange={e=>select(e.target.value)}>
  {Array.from({length:36},(_,i)=>new Date(Date.UTC(+current.slice(0,4),+current.slice(5)-1-i,1)).toISOString().slice(0,7)).map(m=><option key={m}>{m}</option>)}
 </select></label>;
 if(q.isError)return <section>{picker}<Alert type="warning" message="月报读取失败"/></section>;
 if(!q.data)return <Spin/>;
 const d=q.data;
 const t=d.rows.find((r:Row)=>r.kind==="total");
 const f=forecast(d.daily.map((r:Row)=>({...r,unresolved:r.missing})),new Date(d.now));
 const today=d.daily[0];
 const monthEnd=Date.UTC(+month.slice(0,4),+month.slice(5),1);
 const left=(monthEnd-Date.parse(d.now))/86400000;
 const monthly=Number(d.plan.monthly);
 const daily=Number(d.limits.daily_usd);
 const predicted=f&&month===current&&!t.missing?Number(t.usd??0)+f.mean*left:undefined;
 const runway=monthly&&f?.mean&&!t.missing&&month===current?Math.max(0,(monthly-Number(t.usd??0))/f.mean):undefined;
 const dayForecast=f&&!today.missing?Number(today.usd??0)+f.mean*((Date.parse(today.day)+86400000-Date.parse(d.now))/86400000):undefined;
 const rows:Row[]=d.rows.filter((r:Row)=>r.kind===kind);
 const anomalies=d.top.filter((r:Row)=>r.unusual);
 const report={...d,monthForecast:predicted,dayForecast,estimatedDaysToLimit:runway};
 return <>
  <section>
   <div className="line"><h2>月度运营报告 · {d.env}</h2>{picker}<Button onClick={()=>download(report,"operations-"+month)}>导出月报</Button></div>
   <div className="runtime-nodes">
    <article>已知生成费用<b>{usd(t.usd)}</b>{t.calls} 笔 · 待核 {t.missing} 笔</article>
    <article>待核预留<b>{usd(t.pending)}</b>不计入已知费用</article>
    <article>当月预计费用<b>{usd(predicted)}</b>预警线 {monthly?usd(monthly):"未设"}</article>
    <article>距月预警线<b>{runway==null?"—":runway>left?"预计本月内不会触达":runway.toFixed(1)+" 天"}</b>按近七日均值</article>
   </div>
   {month===current&&<div>今日已知生成费 {usd(today.usd)} · 预计 {usd(dayForecast)} · 日上限 {daily?usd(daily):"未设"}</div>}
   {monthly>0&&Math.max(t.usd??0,predicted??0)>=monthly&&<Alert type="warning" message="已知费用或预测达到月预警线"/>}
   {month===current&&daily>0&&Math.max(today.usd??0,dayForecast??0)>=daily&&<Alert type="warning" message="今日费用或预测将达到日上限"/>}
   <small>仅估算 OpenAI 生成费用。前七个完整 UTC 日缺明细或有待核价时暂停预测。月预警不会修改每日准入。<Link to="/recovery">设置预警线</Link></small>
   <div className="line"><h3>费用归因</h3><select aria-label="费用分组" value={kind} onChange={e=>group(e.target.value)}>
    <option value="model">模型</option><option value="owner">负责人 / 签发人</option><option value="key">密钥标签</option><option value="client">用户匿名标记</option>
   </select></div>
   <Grid columns={["分组","笔数","Token","已知费用","待核","预留"]} rows={rows.map(r=>[r.label,r.calls,fmt(r.tokens),usd(r.usd),r.missing,usd(r.pending)])}/>
   <small>各维度最多展示费用前 100 组。匿名标记按密钥隔离，未上报时单独归类。</small>
  </section>
  <section><h2>高成本请求与异常用量</h2>
   <small>费用前 15 笔及异常记录，共最多 100 条。模型至少 10 笔有效样本且单次 Token 超过同月均值 3 倍时标记，共展示 {anomalies.length} 条异常。</small>
   <Grid columns={["序号","时间","请求编号","模型","Token","费用","用量"]} rows={d.top.map((r:Row)=>[r.pos,when(r.started),r.request,r.model,fmt(r.tokens),usd(r.usd),r.unusual?<Tag color="orange">异常</Tag>:"—"])}/>
  </section>
  <section><div className="line"><h2>自动对账 · 生成与嵌入</h2><Link to="/billing">处理账单</Link></div>
   <Grid columns={["UTC 日期","模型","类别","估算","账单","差额","结论"]} rows={d.billing.map((r:Row)=>[String(r.billed).slice(0,10),r.model,r.kind,usd(r.estimate),usd(r.usd),usd(r.delta),r.status==="MATCH"?"一致":r.status==="DIFFERENCE"?"有差额":"缺明细"])}/>
   <small>按账单导入结果自动比对。缺少对方账单或仍有未知费用时不结算、不自动写账。</small>
  </section>
 </>;
}

export function Recovery({data:d,base,auth}:{data:Row}&Context){
 const {message}=App.useApp();
 const cache=useQueryClient();
 const [form,update]=useState<Row>({...d.plan});
 const fields=["samples","failures","cooldown","monthly"];
 const submit=useMutation({
  mutationFn:({id,decision}:{id?:string;decision?:string})=>axios.post(base+"/suite/recovery"+(id?"/"+id+"?decision="+decision:""),
   id?{}:{version:form.version,...Object.fromEntries(fields.map(k=>[k,Number(form[k])]))},{headers:headers(auth),timeout:6000}),
  onSuccess:()=>message.success("已记录操作"),
  onError:e=>message.error(axios.isAxiosError(e)&&e.response?.status===409?"申请过期、重复或版本已变化，请核对列表":"操作未确认，请核对参数、权限和最新状态"),
  onSettled:()=>Promise.all([cache.invalidateQueries({queryKey:["studio",base]}),cache.invalidateQueries({queryKey:["suite",base]})])
 });
 const dirty=fields.some(k=>Number(form[k])!==Number(d.plan[k]));
 const invalid=fields.some(k=>form[k]===""||!Number.isFinite(+form[k]))||+form.failures>+form.samples;
 const [sequence,set]=useState("11010");
 const values=sequence.slice(-Number(form.samples));
 const count=values.split("1").length-1;
 return <>
  <section><div className="line"><h2>自动恢复策略 · {d.env}</h2><Tag>当前项目 v{d.plan.version}</Tag></div>
   <p>当前灰度在最近 {d.plan.samples} 个成功或失败结果中失败达到 {d.plan.failures} 次时自动回退。回退后 {d.plan.cooldown} 分钟内禁止再开灰度。月费用预警 {+d.plan.monthly?usd(d.plan.monthly):"未设置"}。</p>
   <form className="recovery-form" onSubmit={e=>{e.preventDefault();if(dirty&&!invalid&&!submit.isPending)submit.mutate({});}}>
    {fields.map((k,i)=><label key={k}>{["判断窗口（次）","回退阈值（次）","灰度冷却（分钟）","月预警（美元）"][i]}
     <input type="number" required min={[3,1,0,0][i]} max={[20,+form.samples,1440,9999999999][i]} step={i===3?.000001:1}
      value={form[k]} onChange={e=>update({...form,[k]:e.target.value})}/></label>)}
    <Button htmlType="submit" disabled={!dirty||invalid||submit.isPending}>发起审批</Button>
   </form>
   <small>申请 24 小时有效，仅项目负责人或平台管理员可独立审批。同一账号不可自审，版本变化后需重提。月预警不改变实际支付上限。</small>
   <h3>离线故障演练</h3>
   <label>按时间输入结果，1 失败、0 成功　<input aria-label="演练结果序列" value={sequence} maxLength={40} onChange={e=>set(e.target.value.replace(/[^01]/g,""))}/></label>
   <div className="drill-track">{values.split("").map((v,i)=><i key={i} className={v==="1"?"bad":""}>{v}</i>)}</div>
   <b>{invalid?"请先填写有效参数":values.length<+form.samples?"样本不足":count>=+form.failures?"达到回退条件":"保持当前灰度"} · 最近窗口失败 {count} 次</b>
   <small>仅按草案参数推演当前窗口，不修改发布、不发起推理。</small>
  </section>
  <section><h2>审批与审计</h2>
   {!d.requests.length&&"本环境暂无申请。"}
   {d.requests.map((r:Row)=>{
    const expired=r.base_version!==d.plan.version||Date.parse(r.created)+86400000<Date.now();
    return <div key={r.id} className="ops-row"><div>{when(r.created)} · {r.actor} · 基于 v{r.base_version}
     <br/>失败 {r.failures} / {r.samples} · 冷却 {r.cooldown} 分钟 · 月预警 {usd(r.monthly)}</div>
     {r.decision?<span>{r.decision==="APPROVED"?"已批准":"已拒绝"} · {r.reviewer} · {when(r.reviewed)}</span>:
      expired?"已失效":!d.reviewer||r.actor===d.login?"待独立审批":<div>{["APPROVED","REJECTED"].map((v,i)=>
       <Popconfirm key={v} title={i?"拒绝申请？":"批准后将立即应用到当前项目，确认？"} okText="确认" cancelText="取消"
        onConfirm={()=>submit.mutate({id:r.id,decision:v})}><Button disabled={submit.isPending}>{i?"拒绝":"批准"}</Button></Popconfirm>)}</div>}</div>;
   })}
  </section>
  <section><h2>自动回退后验证</h2>
   <Grid columns={["发布","时间","模型","最近终态","失败","结论"]} rows={d.rollbacks.map((r:Row)=>["v"+r.revision,when(r.created),r.model,r.samples,r.failures,
    r.state==="RECOVERED"?"恢复已验证":r.state==="VERIFYING"?"待足量请求":"仍有失败"])}/>
   <small>仅使用回退版本真实流量，最近五个明确终态均成功才标为恢复，不主动产生费用。</small>
  </section>
 </>;
}

export function Signals({rows}:{rows:Row[]}){
 const keys:Record<string,string>={queue:"网关排队",admission:"准入等待",header:"上游响应慢",upstream:"上游错误",access:"访问授权",limit:"配额与限流",unknown:"证据不足"};
 const bySignal=Object.keys(keys).map(signal=>({signal,items:rows.filter(r=>r.signal===signal)})).filter(g=>g.items.length)
   .sort((a,b)=>b.items.length-a.items.length);
 return <section><div className="line"><h2>故障聚类与时间线</h2><Link to="/patrol">查看巡检与恢复 →</Link></div>
  <small>仅按最近异常样本归因，共 {rows.length} 条。临近变更为排查线索，不代表因果。</small>
  {bySignal.map(g=><details key={g.signal}><summary>{keys[g.signal]} · {g.items.length} 条 · {new Set(g.items.map(x=>x.node)).size} 个节点</summary>
   {g.items.slice().reverse().map(r=><div key={r.request} className="ops-row"><span>{when(r.created)} · {r.status} · {r.node} · {r.duration} ms</span>
    <span>{r.action?"此前 "+r.action+" v"+r.version:"未关联变更"} · {r.reason}</span></div>)}</details>)}
 </section>
}

// 仅外推紧邻当前时刻的三个完整时间桶，断流、缺失计量和非连续增长都不能给出触限时间。
export function ForecastRisk(props:Context){
 const q=useSuite(props,"history");
 if(q.isError)return <Alert type="warning" message="容量趋势暂不可用"/>;
 if(!q.data)return <Spin/>;
 const step=300000, end=Math.floor(q.dataUpdatedAt/step)*step;
 const rows=[3,2,1].map(i=>q.data.timeline.find((r:Row)=>Date.parse(r.bucket)===end-i*step));
 const forecastRow=(label:string,key:string,limit:number)=>{
   const rates=rows.map(r=>r?.[key]==null?NaN:Number(r[key])/5);
   const [a,b,c]=rates;
   let eta="样本不足";
   if(!(limit>0))eta="未设上限";
   else if(c>=limit)eta="均速已达上限";
   else if(rates.every(Number.isFinite)){
     if(a<b&&b<c){
       const minutes=Math.ceil((limit-c)*10/(c-a));
       eta=minutes<=60?"约 "+minutes+" 分钟后":"一小时内预计不触限";
     }else eta="未持续增长";
   }
   return [label,...rates.map(v=>Number.isFinite(v)?fmt(v):"—"),fmt(limit),eta];
 };
 return <section><h2>预计触限时间 · 当前项目</h2>
  <Grid columns={["每分钟均值",...rows.map((_,i)=>when(new Date(end-(3-i)*step).toISOString()).slice(-8,-3)), "分钟上限","按最近增速推算"]}
   rows={[forecastRow("请求","calls",q.data.limits.rpm),forecastRow("Token","tokens",q.data.limits.tpm)]}/>
  <small>按北京时间最近三个完整 5 分钟窗口的均速线性推算。请求包含拒绝记录，Token 按已有用量统计。短时尖峰可能提前触限。</small>
 </section>;
}
