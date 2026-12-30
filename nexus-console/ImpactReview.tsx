import {useCallback, useEffect, useMemo, useState} from "react";
import axios from "axios";
import {Alert, Button, Input, Popconfirm, Space, Typography} from "antd";

type Kind = "MODEL" | "PROMPT";
type Summary = {
  kind:Kind; fingerprint:string; evaluation:string; targetDigest:string; scopeDigest:string;
  percent:number; cases:number; expires:number; routeRevision:number; promptVersion:number;
  policyVersion:number; generation:number;
};
type Scope = {base:string;auth:string;kind:Kind;version:number};
const uuid=/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i;

// 每次切换项目、登录态、路由或父版都产生新对象，迟到的旧响应不能绑定到当前发布。
export function useImpact(base:string,auth:string,kind:Kind,version:number,path:string){
  const scope=useMemo(()=>({base,auth,kind,version}),[base,auth,kind,version,path]);
  const [binding,setBinding]=useState<{scope:Scope;id:string}>();
  const id=binding?.scope===scope ? binding.id : undefined;
  const select=useCallback((value?:string)=>setBinding(value?{scope,id:value}:undefined),[scope]);
  return {id,scope,select};
}

export function ImpactReview({id,scope,select}:ReturnType<typeof useImpact>){
  const [input,edit]=useState("");
  const [snapshot,setRow]=useState<{source:Scope;trial:string;data:Summary}>();
  const row=snapshot?.source===scope && snapshot.trial===input.trim()?snapshot.data:undefined;
  const [busy,setBusy]=useState(false);
  const [notice,setNotice]=useState<{message:string;type:"error"|"success"|"warning"}>();
  const trial=input.trim();
  const {base,auth,kind,version}=scope;
  const url=base+"/impacts/"+trial;
  const options={headers:{Authorization:auth,"X-Nexus":"console"},timeout:6000};
  useEffect(()=>{edit("");setRow(undefined);setNotice(undefined)},[scope]);
  useEffect(()=>{
    if(!row)return;
    const timer=setInterval(()=>{
      if(row.expires*1000<=Date.now()){
        setRow(undefined);
        select();
        setNotice({type:"warning",message:"评审已过期，请重新登记。"});
      }
    },1000);
    return ()=>clearInterval(timer);
  },[row,select]);
  async function load(){
    if(!uuid.test(trial)||busy)return;
    setBusy(true);setNotice(undefined);setRow(undefined);select();
    try{
      const {data}=await axios.get<Summary>(url,options);
      if(!["MODEL","PROMPT"].includes(data.kind)||!(data.expires*1000>Date.now())||
        ![data.fingerprint,data.targetDigest,data.evaluation,data.scopeDigest].every(x=>/^[0-9a-f]{64}$/.test(x)))
        throw Error();
      setRow({source:scope,trial,data});
    }catch{
      setNotice({type:"error",message:"无法读取有效评审，请核对项目、编号、版本和权限。"});
    }finally{setBusy(false)}
  }
  async function vote(approved:boolean){
    if(!row||busy)return;
    setBusy(true);setNotice(undefined);
    try{
      await axios.post(url+"/review",{approved,fingerprint:row.fingerprint},options);
      setNotice({type:"success",message:approved?"已记录本人同意。发布时仍须通过全部检查。":"已否决，本次评审不能发布。"});
      if(!approved){select();setRow(undefined)}
    }catch(e){
      const known=axios.isAxiosError(e)&&e.response && e.response.status<500;
      setNotice({type:"error",message:known?"未能登记，请重新核对评审与当前权限。":"提交结果未知。核对原编号和摘要后，只能重试相同决定。"});
      select();setRow(undefined);
    }finally{setBusy(false)}
  }
  const matches=row?.kind===kind && (kind==="PROMPT"?row.promptVersion:row.routeRevision)===version;
  return <details className="impact-review">
    <summary>发布影响评审{id?" · 已关联 "+id:""}</summary>
    <p>已登记项目需两位独立评审人同意。请先核对评测原件和候选摘要。</p>
    <div className="impact-search">
      <Input aria-label="影响评审编号" placeholder="输入评审编号" maxLength={36} value={input} disabled={busy}
        onChange={e=>{edit(e.target.value);setRow(undefined);setNotice(undefined);select()}}/>
      <Button loading={busy} disabled={!uuid.test(trial)} onClick={load}>核对评审</Button>
    </div>
    {notice&&<Alert showIcon {...notice}/>}
    {row&&<>
      <p>评审编号 <Typography.Text copyable>{trial}</Typography.Text></p>
      <p>{row.kind==="MODEL"?"模型":"提示词"} · 发布 {row.percent}% · {row.cases} 题 · 路由 v{row.routeRevision} · 提示词 v{row.promptVersion} · 配置 v{row.policyVersion} · 范围 v{row.generation}</p>
      <p>有效至 {new Date(row.expires*1000).toLocaleString()}</p>
      <dl>{[["候选",row.targetDigest],["评测",row.evaluation],["范围",row.scopeDigest],["评审",row.fingerprint]].map(([label,value])=>
        <div key={label}><dt>{label}摘要</dt><dd><Typography.Text copyable>{value}</Typography.Text></dd></div>)}</dl>
      <Space wrap>
        {[true,false].map(approved=><Popconfirm key={String(approved)} title={approved?"确认已核对原件并同意？":"否决后将阻断此次发布，确认否决？"}
          description={"评审 "+trial} onConfirm={()=>vote(approved)} okText="确认" cancelText="取消">
          <Button danger={!approved} disabled={busy}>{approved?"同意评审":"否决评审"}</Button>
        </Popconfirm>)}
        {matches&&<Button disabled={busy} onClick={()=>select(id?undefined:trial)}>{id?"取消关联":"关联本次发布"}</Button>}
      </Space>
      {!matches&&<p>请到对应发布页面核对父版本后再关联。</p>}
    </>}
  </details>
}
