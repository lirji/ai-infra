import {useState} from "react";
import {Alert,App,Button,Popconfirm,Spin,Tag} from "antd";
import {useMutation,useQuery} from "@tanstack/react-query";
import axios from "axios";

type Context={base:string;auth:string};
type Evidence={request:string;status:number;signal:string;node:string};
type Note=Evidence&{remedy:string;outcome:string;created:string;actor:string;id:string};
const fixes:Record<string,string>={ROLLBACK:"回退发布",CAPACITY:"调整容量",ACCESS:"修正授权",QUOTA:"调整配额",PROVIDER:"恢复上游",POOL:"调整连接池",RETRY_LATER:"等待恢复"};
const stages:Record<string,string>={access:"访问",admission:"准入",queue:"排队",header:"响应头",upstream:"上游",limit:"限流",unknown:"其他"};
const headers=(auth:string)=>({Authorization:auth,"X-Nexus":"console"});
const date=(s:string)=>new Date(s).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false});

export function Knowledge({base,auth,rows}:{rows:Evidence[]}&Context){
 const {message}=App.useApp();
 const [request,pick]=useState(""),[remedy,choose]=useState(""),[outcome,mark]=useState("");
 const [similar,restrict]=useState(false);
 const item=rows.find(r=>r.request===request);
 const q=useQuery<Note[]>({queryKey:["knowledge",base],retry:1,refetchInterval:60000,
  queryFn:async({signal})=>(await axios.get(base+"/suite/knowledge",{headers:headers(auth),signal,timeout:6000})).data});
 const save=useMutation({
  mutationFn:async()=>axios.post(base+"/suite/knowledge",{request,remedy,outcome},{headers:headers(auth),timeout:7000}),
  onSuccess:()=>{message.success("已记录复核结论");choose("");mark("");},
  onError:e=>message.error(axios.isAxiosError(e)&&e.response?.status===409?"记录重复或异常已不可用":"未确认写入，请刷新后核对"),
  onSettled:()=>q.refetch()
 });
 if(q.isError)return <Alert type="warning" message="故障知识库暂不可用"/>;
 if(!q.data)return <Spin/>;
 const matches=q.data.filter(n=>item&&n.signal===item.signal&&n.status===item.status&&n.request!==item.request);
 const visible=similar&&item?matches:q.data;
 return <section>
  <div className="line"><h2>故障知识库 · 当前项目</h2><Tag>{q.data.length} 条记录</Tag></div>
  <small>最近 200 条人工复核记录。按故障阶段和状态码关联其他请求。记录处置结果不会执行操作。</small>
  {rows.length>0?<div className="handover-row">
   <select aria-label="关联异常请求" value={request} onChange={e=>{pick(e.target.value);restrict(!!e.target.value);choose("");mark("")}}>
    <option value="">选择异常请求</option>{rows.map(r=><option key={r.request} value={r.request}>{r.status} · {r.node} · {stages[r.signal]} · {r.request.slice(0,8)}</option>)}
   </select>
   <select aria-label="已执行的处置" value={remedy} onChange={e=>choose(e.target.value)}><option value="">已执行的处置</option>
   {Object.entries(fixes).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select>
   <select aria-label="复核结论" value={outcome} onChange={e=>mark(e.target.value)}><option value="">复核结论</option><option value="RESOLVED">已恢复</option><option value="PERSISTING">仍异常</option></select>
   <Popconfirm title="确认已实际执行处置并核对结果？" onConfirm={()=>save.mutate()}>
    <Button disabled={!item||!remedy||!outcome} loading={save.isPending}>记录结论</Button>
   </Popconfirm>
  </div>:<small>当前没有可关联的异常样本。</small>}
  {item&&<label><input type="checkbox" checked={similar} onChange={e=>restrict(e.target.checked)}/> 仅看同类请求 · {matches.length} 条处置记录</label>}
  {!visible.length&&<p>当前范围暂无处置记录。</p>}
  {visible.map(n=><div className="ops-row" key={n.id}>
   <span>{date(n.created)} · {n.status||"无状态码"} · {stages[n.signal]} · {n.request.slice(0,8)}</span>
   <b>{fixes[n.remedy]}</b><span>{n.actor} <Tag color={n.outcome==="RESOLVED"?"green":"orange"}>{n.outcome==="RESOLVED"?"已恢复":"仍异常"}</Tag></span>
  </div>)}
 </section>
}

export function Retention({base,auth}:Context){
 const [days,set]=useState(90);
 const q=useQuery<{workspace:string;project:number;events:{seq:string;delivered:string}[]}>({
  queryKey:["event-archive",base,days],retry:1,
  queryFn:async({signal})=>(await axios.get(base+"/suite/archive?days="+days,{headers:headers(auth),timeout:7000,signal})).data});
 function download(){
  if(!q.data)return;
  const a=document.createElement("a");
  a.href=URL.createObjectURL(new Blob([JSON.stringify(q.data,null,2)],{type:"application/json"}));
  a.download="events-"+q.data.workspace+"-"+q.data.project+"-"+days+"d.json";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1500);
 }
 return <section><h2>运营事件保留与归档</h2>
  <div className="line"><label>仅预览已投递超过　<select aria-label="事件保留天数" value={days} onChange={e=>set(+e.target.value)}>
   {[30,90,180,365].map(n=><option key={n} value={n}>{n} 天</option>)}</select>　的副本</label>
   <Button onClick={download} disabled={!q.data?.events.length||q.isError}>导出本批事件</Button></div>
  {q.isError?<Alert type="warning" message="归档范围读取失败"/>:q.data?<div>本批 {q.data.events.length} 条，按序号最多 500 条。{q.data.events.length>0&&"起始编号 "+q.data.events[0].seq}</div>:<Spin/>}
  <small>页面仅提供预览与导出。清理需通过本机命令另外生成归档并校验摘要。计费、审计、待投递事件均保留。</small>
 </section>
}

const template=JSON.stringify({model:"nexus-chat",messages:[{role:"user",content:"你好"}],max_tokens:32,stream:true},null,2);
function inspect(text:string){
 if(new TextEncoder().encode(text).length>65536)return "413 · 请求体超过 64 KiB";
 try{
  const v=JSON.parse(text);
  if(!v||typeof v!=="object"||Object.keys(v).some(k=>!["model","messages","max_tokens","stream"].includes(k)))return "400 · 存在不支持的参数";
  if(v.model!=="nexus-chat")return "404 · 需要使用 nexus-chat";
  if(!Array.isArray(v.messages)||!v.messages.length||v.messages.some((m:Record<string,unknown>)=>!m||!["system","user","assistant"].includes(String(m.role))||typeof m.content!=="string"||!m.content))return "400 · 消息格式不正确";
  if(("max_tokens" in v&&(!Number.isInteger(v.max_tokens)||v.max_tokens<1||v.max_tokens>2048))||("stream" in v&&typeof v.stream!=="boolean"))return "400 · 参数范围不正确";
  return "基础格式通过 · "+(v.stream?"流式 SSE，检查 [DONE]":"普通 JSON")+" · "+v.messages.length+" 条消息";
 }catch{return "400 · 无法解析 JSON"}
}
export function Playground(){
 const [text,set]=useState(template);
 return <section><h2>离线请求沙箱</h2>
  <p>仅在浏览器检查基础格式，不发送请求，不保存正文。真实鉴权、额度与模型限制仍由网关处理。</p>
  <textarea aria-label="沙箱请求体" rows={9} maxLength={65537} value={text} onChange={e=>set(e.target.value)} spellCheck={false}/>
  <div className="line"><span aria-live="polite">{inspect(text)}</span><Button onClick={()=>set(template)}>还原示例</Button></div>
  <details><summary>运行独立模拟网关</summary><p>在项目目录运行 <code>python3 scripts/sandbox.py --serve</code>。按命令输出的临时地址请求，使用模拟凭据 Bearer test，回车关闭。仅用于测试数据。</p></details>
 </section>
}
