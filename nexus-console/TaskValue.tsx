import {useEffect, useRef, useState} from "react";
import {Alert, Button, Descriptions, Form, Input, Modal, Space, Typography} from "antd";
import axios from "axios";

type Filters = {app:string; from:string; until:string; version?:string};
type Value = {
  decision:"REVIEW"|"HOLD"; cutoff:number; revision:number; reasonCodes:string[];
  knownUsd:string; usdPerSolved:string|null; usdPerAiOnly:string|null; roi:string|null;
  economics?:{costPerResolutionUsd:string|null;aiOnlyRate:string|null;reopenRate:string|null;severePerThousand:string|null};
  counts:{tasks:number; aiOnly:number|null; assistedSolved:number|null; unknown:number|null};
};
const reasons:Record<string,string> = {
  LEGACY_RECALC_REQUIRED:"旧版结单归因和工时需重新核算",
  LABOR_UNVERIFIED:"工时来源或分摊待核",
  EXPENSE_GAP:"成本项覆盖不全", CONTROL_MISSING:"缺少同类对照", QUALITY_GAP:"质量对照未通过",
  INVESTMENT_GAP:"缺少新增投入", CRITICAL_ERROR:"出现关键错误", LABOR_RATE_GAP:"缺少工时单价",
  FINANCE_GAP:"缺少财务基线", HANDLING_GAP:"人工记录不完整",
  COST_GAP:"费用或工单尚未核齐", OUTCOME_OR_STEP_GAP:"结单观察期或步骤凭证不完整",
};
const percent = (s:string|null) => s===null ? "待核实" : (Number(s)*100).toFixed(2)+"%";
const money = (s:string|null) => s===null ? "暂不可算" : s+" USD";

export default function TaskValue({base,auth,close}:{base:string;auth:string;close:()=>void}) {
  const active=useRef<AbortController|null>(null);
  const [report,show]=useState<Value>();
  const [error,warn]=useState("");
  const [busy,loading]=useState(false);
  function reset() {
    active.current?.abort();
    active.current=null;
    show(undefined);
    warn("");
    loading(false);
  }
  useEffect(()=>{reset();return ()=>active.current?.abort()},[base,auth]);
  async function load({app,from,until,version}:Filters) {
    reset();
    const start=Date.parse(from+"T00:00:00Z")/1000;
    const end=Date.parse(until+"T00:00:00Z")/1000+86400;
    if (!(end>start && start>=0 && end-start<=31*86400)) {
      warn("请选择先后有序且不超过 31 天的日期。");
      return;
    }
    const source=new AbortController();
    active.current=source;
    loading(true);
    try {
      const {data}=await axios.get<Value>(base+"/ops/billing/task-costs/value",{
        headers:{Authorization:auth,"X-Nexus":"console"}, signal:source.signal, timeout:6000,
        params:{app,start,end,basis:"confirmed",version:version||undefined},
      });
      if (source.signal.aborted) return;
      if (!data.counts || !Array.isArray(data.reasonCodes)) throw Error();
      show(data);
    } catch (e) {
      if (source.signal.aborted) return;
      const status=axios.isAxiosError(e)?e.response?.status:0;
      warn(status===403?"当前账号无权查看该应用的工单费用。":status===404?
        "没有匹配的核算记录，请核对创建日期和版本。":"未能读取核算结果，请稍后重试。");
    } finally {
      if (!source.signal.aborted) loading(false);
    }
  }
  return <Modal open title="工单费用与解决情况" onCancel={close} footer={null} width={680}>
    <p>按工单创建日查询已确认账单。起止日均包含在内，最多 31 天。</p>
    <Form<Filters> layout="vertical" onFinish={load} onValuesChange={reset}>
      <Form.Item name="app" label="应用代号" rules={[{required:true,pattern:/^[a-zA-Z0-9_.:-]{1,128}$/,message:"请输入有效的应用代号"}]}>
        <Input placeholder="例如 support" maxLength={128}/>
      </Form.Item>
      <Space wrap align="start">
        <Form.Item name="from" label="起始日 · UTC" rules={[{required:true,message:"请选择起始日"}]}><Input type="date"/></Form.Item>
        <Form.Item name="until" label="结束日 · UTC" rules={[{required:true,message:"请选择结束日"}]}><Input type="date"/></Form.Item>
      </Space>
      <Form.Item name="version" label="核算版本" rules={[{pattern:/^[a-f0-9]{64}$/,message:"请输入完整的 64 位版本摘要"}]}>
        <Input placeholder="留空读取最新版本" allowClear/>
      </Form.Item>
      <Form.Item><Button aria-label="查询工单费用" htmlType="submit" type="primary" loading={busy}>查询工单费用</Button></Form.Item>
    </Form>
    {error && <Alert showIcon type="warning" message={error}/>}
    {report && <Space direction="vertical" style={{width:"100%"}} aria-live="polite">
      <Alert showIcon type={report.decision==="HOLD"?"warning":"info"}
        message={report.decision==="HOLD"?"资料待补齐":"待财务复核"}
        description={report.reasonCodes.map(r=>reasons[r]??"待核验").join("、") || undefined}/>
      <Typography.Text type="secondary">第 {report.revision} 版 · 截至 {new Date(report.cutoff*1000).toISOString().slice(0,19).replace("T"," ")} UTC</Typography.Text>
      <Descriptions size="small" column={{xs:1,sm:1,md:2,lg:2,xl:2,xxl:2}} bordered>
        <Descriptions.Item label="纳入工单">{report.counts.tasks}</Descriptions.Item>
        <Descriptions.Item label="仍待核实">{report.counts.unknown??"待复算"}</Descriptions.Item>
        <Descriptions.Item label="AI 独立解决">{report.counts.aiOnly??"待复算"}</Descriptions.Item>
        <Descriptions.Item label="人工辅助解决">{report.counts.assistedSolved??"待复算"}</Descriptions.Item>
        <Descriptions.Item label="已知推理费">{money(report.knownUsd)}</Descriptions.Item>
        <Descriptions.Item label="投资回报率">{report.roi===null?"暂不可算":(Number(report.roi)*100).toFixed(2)+"%"}</Descriptions.Item>
        <Descriptions.Item label="每解决一单">{money(report.usdPerSolved)}</Descriptions.Item>
        <Descriptions.Item label="每独立解决一单">{money(report.usdPerAiOnly)}</Descriptions.Item>
      </Descriptions>
      <Typography.Text type="secondary">以上两项单均费用使用全部推理费，分别除以解决总数和 AI 独立解决数。</Typography.Text>
      {report.economics&&<Descriptions title="综合成本与质量" size="small" column={1} bordered>
        <Descriptions.Item label="每解决一单的总成本">{money(report.economics.costPerResolutionUsd)}</Descriptions.Item>
        <Descriptions.Item label="AI 独立解决率">{percent(report.economics.aiOnlyRate)}</Descriptions.Item>
        <Descriptions.Item label="观察期重开率">{percent(report.economics.reopenRate)}</Descriptions.Item>
        <Descriptions.Item label="每千单严重错误">{report.economics.severePerThousand??"待核实"}</Descriptions.Item>
      </Descriptions>}
    </Space>}
  </Modal>;
}
