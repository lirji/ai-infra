import { useState } from "react";
import { Alert, App, Button, Popconfirm } from "antd";
import { useQuery, useQueryClient, useMutation } from "@tanstack/react-query";
import axios from "axios";

type Context={base:string;auth:string};
type Session={id:string;login:string;browser:string;last_seen?:string;client_ip?:string;device?:string;issued_at?:string;expires_at:string;enterprise:boolean;current_session:boolean};
type Database={slow:{pid:number;seconds:number;wait_event_type?:string;wait_event?:string;blockers:number}[];
  scans:{relname:string;seq_scan:number;seq_tup_read:number;idx_scan?:number}[]};
type Policy={version:number;gap:number;cutoff:number;warning:number;shadow:boolean;archived?:string;approved_run?:string};
type Flow={created:string;status:number;model:string;source:string;duration:number;reason:string};
const date=(s?:string)=>s?new Date(s).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false}):"时间未知";
const headers=(auth:string)=>({Authorization:auth,"X-Nexus":"console"});
function useRead<T>({base,auth}:Context,name:string,interval:number){
  return useQuery({queryKey:["operations",base,name],retry:false,refetchInterval:interval,
    queryFn:async({signal})=>(await axios.get<T>(base+"/governance/"+name,{headers:headers(auth),signal,timeout:4000})).data});
}

export function Requests(props:Context){
  const q=useRead<Flow[]>(props,"flow",10000);
  return <section><h2>当前项目 · 最近请求</h2>
    {q.isError?"请求记录暂不可用":!q.data?"读取中…":!q.data.length?"暂无请求":q.data.map((r,i)=>
      <div className="ops-row" key={i}><span>{date(r.created)}　<b className={r.status>=400?"fault":""}>{r.status}</b> · {r.duration} ms</span>
        <span>{r.model} · {r.source} · {r.reason}</span></div>)}
    <small>北京时间 · 最近 8 条决策，每 10 秒刷新。隐藏请求正文、密钥和用户信息。</small>
  </section>;
}

function DatabaseCheck(props:Context){
  const q=useRead<Database>(props,"database",15000);
  return <section>
    <div className="line"><h2>慢 SQL · 当前数据库</h2><Button size="small" loading={q.isFetching} onClick={()=>q.refetch()}>重新采样</Button></div>
    {q.isError?"数据库采样暂不可用":!q.data?"读取中…":<>
      <small>每 15 秒采集当前服务账号运行超过 1 秒的查询，最长 20 条。只显示进程和等待信息。</small>
      {!q.data.slow.length?"本次未发现慢查询":q.data.slow.map(r=><div className="ops-row" key={r.pid}>
        <b>PID {r.pid} · {r.seconds} 秒</b><span>{r.wait_event_type??"执行中"} {r.wait_event} · {r.blockers} 个阻塞进程</span></div>)}
      <details><summary>顺序扫描读取行数前五的表</summary>
        {q.data.scans.map(r=><div className="ops-row" key={r.relname}><b>{r.relname}</b>
          <span>读 {r.seq_tup_read.toLocaleString()} 行 · 顺扫 {r.seq_scan} 次 · 索引扫描 {r.idx_scan??"—"} 次</span></div>)}
        <small>自统计重置起累计。小表顺扫可能更快，优化前请核对执行计划。</small></details>
    </>}
  </section>;
}
const describe=(p:Policy)=>["质量差 "+p.gap+" 个百分点","阈值 "+p.cutoff,"预警 "+p.warning+"%",p.shadow?"观察":"生效"];
export function Operations(props:Context & {data:{history:Policy[];routing:Policy}}){
  const q=useRead<Session[]>(props,"sessions",30000);
  const client=useQueryClient();
  const {message}=App.useApp();
  const [filter,setFilter]=useState("");
  const {base,auth,data:{history,routing}}=props;
  const action=useMutation({
    mutationFn:(url:string)=>axios.post(base+url,{},{headers:headers(auth),timeout:8000}),
    onSuccess:()=>message.success("操作成功"),
    onError:(e)=>message.error(axios.isAxiosError(e)&&e.response?.status===409?"会话或版本已变化，或原评测不再有效":"无法确认操作结果，请核对刷新后的列表"),
    onSettled:async()=>{await Promise.all([q.refetch(),client.invalidateQueries({queryKey:["studio",base]})]);},
  });
  return <>
    <section><div className="line"><h2>工作区会话 · {q.data?.length??"—"}</h2>
      <Button size="small" onClick={()=>q.refetch()} loading={q.isFetching}>刷新会话</Button></div>
      <small>仅显示未到期记录，登录状态由下次请求验证。撤销后该标签页需重新登录。时间均为北京时间。</small>
      {q.isError?<Alert type="warning" message="会话暂不可用"/>:<>
        <input aria-label="筛选登录账号" placeholder="按账号筛选" className="ops-input" value={filter} onChange={e=>setFilter(e.target.value)}/>
        <div className="session-list">{q.data?.filter(r=>r.login.includes(filter)).map(r=>
          <div key={r.id} className="ops-row"><div><b>{r.login}</b> · {r.enterprise?"企业":"本地"} · {r.device} {r.browser} · {r.client_ip} · {r.id.slice(0,8)}
            <br/><small>{date(r.issued_at)} 至 {date(r.expires_at)} · 最近活动 {date(r.last_seen)}</small></div>
            {r.current_session?<b>当前会话</b>:<Popconfirm title={"撤销 "+r.login+" 的 "+r.browser+" 会话？"} okText="撤销" cancelText="取消"
              onConfirm={()=>action.mutate("/governance/sessions/"+r.id+"/terminate")}>
              <Button danger size="small" disabled={action.isPending}>撤销会话</Button></Popconfirm>}
          </div>)}</div>
      </>}
    </section>
    <section><h2>路由策略历史 · 当前 v{routing.version}</h2>
      <div>{describe(routing).join(" · ")}</div>
      <small>显示最近 30 次手动发布前的快照。恢复会创建新版本，生效模式须重新通过原评测校验。</small>
      {!history?.length?"升级后暂无历史快照":history.map(h=><div className="ops-row" key={h.version}>
        <div><b>v{h.version}</b> · {date(h.archived)} 归档<br/>
          {describe(h).map((s,i)=><span key={i} className={s!==describe(routing)[i]?"ops-change":""}>{s}　</span>)}
          {h.approved_run&&<small>评测 {h.approved_run}</small>}</div>
        <Popconfirm title={`将 v${h.version} 的配置发布为 v${routing.version+1}？`} okText="确认发布" cancelText="取消"
          onConfirm={()=>action.mutate(`/platform/policy/restore?version=${routing.version}&target=${h.version}`)}>
          <Button size="small" disabled={action.isPending}>恢复版本</Button>
        </Popconfirm>
      </div>)}
    </section>
    <DatabaseCheck {...props}/>
  </>;
}
