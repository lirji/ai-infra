import BusinessDetails from "./BusinessDetails"
import {useQuery} from "@tanstack/react-query"
import {Alert,Table,Tag} from "antd"
import {http} from "./Shell"

type Run={run:string;created:string;baseline:number;mode:"LIVE"|"SANDBOX";decision:"HOLD"|"REVIEW"|"SANDBOX";model?:string;fresh:boolean;summary:string}
type Summary={reasons?:{code:string;against:string}[];reason?:string;cases?:number;passed?:number;p95Ms?:number;mrr?:number;observations?:{candidate:{cases:number;p95Ms:number;score:number;usdPerSuccess:string}}}

function metrics(row:Run) {
  const data=JSON.parse(row.summary) as Summary
  const result=data.observations?.candidate
  if(result)return result.cases+" 例 · "+result.p95Ms+" ms · 评分 "+result.score+" · $"+result.usdPerSuccess+"/次"
  if(data.reasons?.length){
    const codes:Record<string,string>={INPUT_REGRESSION:"输入增长",LATENCY_REGRESSION:"时延上升",TASK_COST_REGRESSION:"成本上升",RETRIEVAL_REGRESSION:"检索退化",INCOMPARABLE:"口径变化"}
    return [...new Set(data.reasons.map(r=>codes[r.code]??"证据不完整"))].join("、")
  }
  if(data.cases)return data.passed+"/"+data.cases+" 例 · "+data.p95Ms+" ms · MRR "+data.mrr?.toFixed(3)
  return "证据缺失或指标退化"
}

// 服务端只读记录与本机导入分开呈现。即使清空文件，也不能改变真实门禁。
export default function BusinessHistory({scope,base,auth}:{scope:string;base:string;auth:string}){
  const history=useQuery({queryKey:["business-history",scope],refetchInterval:60000,retry:false,
    queryFn:async({signal})=>{
      const {data}=await http.get<Run[]>(base+"/business-reviews",{signal,headers:{Authorization:auth}})
      if(!Array.isArray(data))throw Error()
      return data
    }})
  if(history.isError)return <Alert type="warning" message="评测历史暂不可用，发布时仍会核对服务端记录"/>
  if(!history.data?.length)return null
  const runs=history.data
  const blocked=["LIVE","SANDBOX"].some(mode=>runs.find(r=>r.mode===mode)?.decision==="HOLD")
  return <>
    {blocked&&<Alert showIcon type="error" message="历史记录中有评测被拦截，请按候选模型核对当前结果"/>}
    <details><summary>服务端评测历史 · 最近 {runs.length} 次</summary>
      <Table<Run> size="small" rowKey="run" dataSource={runs} scroll={{x:750}} pagination={{pageSize:5,hideOnSinglePage:true}}
        columns={[
          {title:"时间",render:(_,r)=>new Date(r.created).toLocaleString()},
          {title:"基线 / 候选",render:(_,r)=>"v"+r.baseline+" / "+(r.model??"隔离环境")},
          {title:"结果",render:(_,r)=><Tag color={r.decision==="HOLD"?"red":"default"}>
            {r.decision==="HOLD"?"拦截":r.mode==="SANDBOX"?"仅回放":r.fresh?"可复核":"已过期"}</Tag>},
          {title:"通过情况与 P95",render:(_,r)=>metrics(r)},
          {title:"分析",render:(_,r)=>{
            const {suite,reason}=JSON.parse(r.summary)
            return suite?.operations?<BusinessDetails key={scope+r.run} suite={suite}/>:reason??"—"
          }}
        ]}/>
    </details>
  </>
}
