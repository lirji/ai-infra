import {useQuery} from "@tanstack/react-query"
import {Spin} from "antd"
import {Pulse} from "./OperationsLive"
import type {Row} from "./OperationsTable"
import {ReadError,http} from "./Shell"
import "./operations-dashboard.css"

// 首页和只读监控共用同一份授权查询，避免为健康摘要加载审批、题库和账务模块。
export default function HomeHealth({base,auth}:{base:string;auth:string}){
  const q=useQuery<Row>({
    queryKey:["ops",base,"/"],
    refetchInterval:5000,
    queryFn:async({signal})=>(await http.get(base+"/ops/live",{headers:{Authorization:auth},signal})).data,
  })
  if(q.isError)return <ReadError error={q.error} retry={()=>q.refetch()}/>
  if(!q.data)return <Spin/>
  return <div className="operations" data-area="live">
    <Health data={q.data}/><Pulse d={q.data} path="/"/>
  </div>
}

function Health({data:d}:{data:Row}){
    const rows = d.points.slice(-16, -1),
      sum = (k: string) =>
        rows.reduce((a: number, x: Row) => a + Number(x[k] || 0), 0);
    const offline = d.nodes.filter((x: Row) => !x.online).length;
    const wait = Math.max(0, ...d.lanes.map((x: Row) => +x.age || 0));
    return (
      <section>
        <h2>近 15 分钟运行健康度</h2>
        <p>
          {sum("calls")
            ? Math.max(
                0,
                Math.round(
                  100 * (1 - sum("errors") / sum("calls")) -
                    20 * offline -
                    Math.min(20, wait / 3),
                ),
              ) + " / 100"
            : "无调用样本"}
          　成功率计分，每个离线节点扣 20，排队每 3 秒扣 1（最多 20）。
        </p>
        <p>
          每分钟 Token 峰值 {Math.max(0, ...rows.map((r: Row) => +r.tokens))} ·{" "}
          {offline
            ? "优先检查节点心跳"
            : wait > 30
              ? "优先检查工作池容量"
              : sum("errors")
                ? "存在失败，请按请求号核对上游响应"
                : "未发现上述异常"}
        </p>
      </section>
    );
}
