import {useEffect} from "react"
import {useQuery} from "@tanstack/react-query"
import {Alert,Button} from "antd"
import axios from "axios"
import {http} from "./Shell"

const labels:Record<string,string>={
  LIVE_AGE:"正式评测缺失或超过 24 小时",
  SANDBOX_AGE:"隔离评测缺失或超过 26 小时",
  LIVE_EVIDENCE:"同目标的费用、质量或时延证明不足",
  PORTFOLIO:"业务场景回归未通过",
  LINKED_EVIDENCE:"请复核制品版本、逐笔决策与提示词"
}
type Result={schema:string;project:number;expected:number;deployment:string;eligibleForReview:boolean;checks:{code:string;status:string}[]}
type Props={onBlocked:(value:string)=>void;simulated:boolean;scope:string;base:string;auth:string;project:number;expected:number;deployment:string}

export default function ReleaseReadiness({simulated,onBlocked,scope,base,auth,project,expected,deployment}:Props){
  const result=useQuery({
    queryKey:["release-readiness",scope,project,expected,deployment],retry:false,gcTime:0,
    queryFn:async({signal})=>{
      const {data}=await http.get<Result>(base+"/release-readiness",{
        headers:{Authorization:auth},params:{deployment,expected},signal,timeout:5000
      })
      if(data.schema!=="release-readiness/1"||data.project!==project||data.expected!==expected||
        data.deployment!==deployment||!Array.isArray(data.checks)||!data.checks.length||
        typeof data.eligibleForReview!=="boolean"||
        data.eligibleForReview!==data.checks.every(row=>row.status==="PASS")) throw Error()
      return data
    }
  })
  useEffect(()=>{
    if(!simulated&&result.data&&!result.isError){
      onBlocked(result.data.eligibleForReview?"":JSON.stringify([scope,expected,deployment]))
    }
  },[simulated,onBlocked,result.data,result.isError,scope,expected,deployment])
  if(result.isFetching)return <p role="status">正在核对候选模型的评测记录…</p>
  if(result.isError||!result.data){
    const status=axios.isAxiosError(result.error)?result.error.response?.status:0
    const message=status===403?"无权查看候选评测":status===409?"路由已变化，请刷新后重新选择":
      status===404?"当前项目找不到该候选模型":"暂时无法核对候选评测"
    return <Alert showIcon type="warning" message={message} action={!status||status>=500?
      <Button size="small" onClick={()=>result.refetch()}>重试</Button>:undefined}/>
  }
  const blocked=result.data.checks.filter(row=>row.status!=="PASS")
  return <Alert showIcon type={blocked.length?"warning":"success"}
    message={blocked.length?(simulated?"候选评测未通过，仅可模拟演练":"候选评测未通过"):"候选评测通过，提交时将再次核对"}
    description={blocked.length?blocked.map(row=>labels[row.code]??"存在未核实的检查项").join("。"):undefined}/>
}
