import {ReadError} from "./Shell";
import {Workbench} from "./Workbench";
import { Ballots, Charge, Advice } from "./Assurance";
import { lazy, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Alert,
  Popconfirm,
  App,
  Button,
  Input,
  Modal,
  Select,
  Space,
  Tag,
  Spin,
} from "antd";
import { Link } from "react-router-dom";
import axios from "axios";
import "./operations-dashboard.css";
import {grid,money,type Row} from "./OperationsTable";
import {Pulse,Diagnostics} from "./OperationsLive";

const Quality=lazy(()=>import("./OperationsQuality"));
const TaskValue=lazy(()=>import("./TaskValue"));
const BillingLines=lazy(()=>import("./BillingLines"));

export default function Operations({
  path,
  auth,
  base,
  restricted = false,
  admin = false,
}: {
  path: string;
  auth: string;
  base: string;
  restricted?: boolean;
  admin?: boolean;
}) {
  const [valueOpen, setValueOpen] = useState(false);
  const [selected, openLines] = useState("");
  const [period, selectPeriod] = useState("day");
  const area = ["/", "/nodes", "/cache"].includes(path)
    ? "live"
    : ["/benchmark", "/routing", "/prompts"].includes(path)
      ? "quality"
      : path.slice(1);
  const [edit, set] = useState<Row>(),
    [busy, lock] = useState(false);
  const { message } = App.useApp();
  const headers = { Authorization: auth, "X-Nexus": "console" };
  const get = async (url: string, signal: AbortSignal) =>
    (await axios.get(base + url, { headers, signal, timeout: 6000 })).data;
  const q = useQuery<Row>({
    queryKey: ["ops", base, path],
    refetchInterval: area === "live" ? 5000 : 30000,
    queryFn: async ({ signal }) => {
      const data = await get("/ops/" + area, signal);
      if (admin&&base.endsWith("/1")&&["/billing","/benchmark"].includes(path)) data.lab=await get("/ops/lab",signal)
      if (admin&&path==="/access") data.deployment=await get("/ops/live",signal)
      if (area === "incidents") data.alerts = await get("/alerts?runtime=true", signal);
      return data;
    },
  });
  async function send(target:string,body:Row){
    lock(true);
    try{
     await axios.post(base+"/ops/"+target,body,{headers,timeout:8000})
     message.success("操作已记录")
     return true
    }catch{message.error("操作未确认，请检查输入、任务状态及权限");return false}
    finally{await q.refetch();lock(false)}
  }
  async function review(body: Row) {
    lock(true);
    try {
      await axios.post(
        base + "/ops/review/" + body.kind + "/" + body.id,
        body,
        { headers, timeout: 6000 },
      );
      message.success("已记录审核结果");
      return true;
    } catch {
      message.error("未确认写入，请刷新后核对状态和凭据");
      return false;
    } finally {
      await q.refetch();
      lock(false);
    }
  }
  async function save(body: Row) {
    lock(true);
    try {
      const owner = area === "access";
      await axios.post(
        base +
          "/ops/" +
          (owner
            ? "owner/" + body.id
            : path === "/cache"
              ? "reject/" + body.id
              : "incident"),
        owner
          ? {
              version: body.version,
              person: body.principal,
              team: body.department,
            }
          : body,
        { headers, timeout: 6000 },
      );
      set(undefined);
      message.success("已记录");
    } catch {
      message.error("未确认写入，请核对权限、最新状态和输入");
    } finally {
      await q.refetch();
      lock(false);
    }
  }
  const d = q.data;
  if(q.isError)return <ReadError error={q.error} retry={()=>q.refetch()}/>;
  if (!d) return <Spin />;
  const periods: Row[] = (d.periods || [])
    .filter((r: Row) => r.span === period)
    .map((r: Row) => ({ ...r, invoice: r.usd }));
  // 按 UTC 日汇总全部已结束账期，避免周月重复和最近 200 条明细截断。
  const today=new Date().toISOString().slice(0,10)
  const issues=(d.periods||[]).filter((r:Row)=>r.span==="day"&&r.billed<today)
    .reduce((a:Row,r:Row)=>({
      groups:a.groups+Number(r.exceptions), missing:a.missing+Number(r.missing_invoice),
      differences:a.differences+Number(r.differences), unresolved:a.unresolved+Number(r.unresolved)
    }),{groups:0,missing:0,differences:0,unresolved:0})
  const closed = d.incidents?.filter((r: Row) => r.seconds != null) || [];
  const anomalies = d.daily?.filter(
    (r: Row, i: number) =>
      i < 24 && r.baseline > 0 && r.amount > 2 * r.baseline,
  );
  return (
    <div className="operations" data-area={area}>
      <Workbench path={path} d={d} busy={busy} send={send}/>
      {area === "live" && <Pulse d={d} path={path} />}
      {path === "/cache" && d.savings && (
        <section>
          <h2>缓存收益与复核</h2>
          <p>
            UTC 今日 · 节省 {money(d.savings.gross)} · 全项目嵌入成本{" "}
            {money(d.savings.embedding)} · 扣除全部嵌入后的净额{" "}
            {d.savings.unresolved === 0
              ? money(d.savings.gross - d.savings.embedding)
              : "待同步或待核"}
          </p>
          <p>
            分项计量启用后 · 缓存专用嵌入 {money(d.savings.cache_cost)} ·
            已计价净节省{" "}
            {d.savings.unknown_embeddings
              ? "待核"
              : money(d.savings.tracked - d.savings.cache_cost)}{" "}
            · 污染拦截 {d.savings.blocked} 次
          </p>
          <h3>相似问法聚类 · 近 7 天</h3>
          {grid(
            d.clusters || [],
            "cluster_id cache_task variants calls hits similarity threshold blocked",
          )}
          <p>嵌入包括会话摘要，约每分钟同步一次。下表为最近 50 次向量命中。</p>
          {grid(
            d.matches,
            "created model topic_hash similarity threshold rejected_by",
            admin
              ? (r) =>
                  !r.rejected_by && (
                    <Popconfirm
                      title="标记误命中并使本项目已有缓存全部失效？"
                      onConfirm={() => save({ id: r.id })}
                    >
                      <Button disabled={busy}>标记误命中</Button>
                    </Popconfirm>
                  )
              : undefined,
          )}
        </section>
      )}
      {path === "/benchmark" && admin && (
        <Ballots key={base} promote={base.endsWith("/1") ? ({id,...body})=>send("regression/"+id,body) : undefined} rows={d.review || []} submit={review} busy={busy} />
      )}
      {path==="/benchmark" && d.experiments && <section>
        <h2>质量门禁趋势</h2>
        <p>仅比较题库指纹一致的批次。空值表示未取得分数。</p>
        {grid(d.experiments.map((r:Row)=>({...r,fingerprint:r.fingerprint?.slice(0,12)})),"run_no created fingerprint total full_hits mini_hits auto_hits reason")}
      </section>}
      {area === "quality" && <Quality d={d} path={path} base={base} />}
      {area === "billing" && (
        <>
          <section>
            <div className="opline">
              <h2>账单核对 · UTC</h2>
              <Button onClick={()=>setValueOpen(true)}>核算工单费用</Button>
            </div>
            {valueOpen && <TaskValue key={base} base={base} auth={auth} close={()=>setValueOpen(false)}/>}
            <p>估算和供应商账单按日、模型及用途匹配。未导入的账单保留为空。</p>
            {issues.groups>0&&<Alert showIcon type={issues.differences?"error":"warning"}
              message={`已结束账期有 ${issues.groups} 个异常分组`}
              description={`缺供应商账单 ${issues.missing} 组，金额不一致 ${issues.differences} 组，待核请求 ${issues.unresolved} 笔。请按日核对明细，冻结金额不能当作实付金额。`}/>}
            {anomalies.length > 0 && (
              <Alert
                type="warning"
                message={
                  "已估费用超过前七日均值两倍 · " +
                  anomalies
                    .map((r: Row) => String(r.billed).slice(0, 10))
                    .join("、")
                }
              />
            )}
            <p>
              按完整周期合计已知金额。周报从周一开始，资料不全时不计算差额。
              <Select
                aria-label="报表周期"
                value={period}
                onChange={(v) => {
                  selectPeriod(v);
                  openLines("");
                }}
                options={[
                  { value: "day", label: "日报" },
                  { value: "week", label: "周报" },
                  { value: "month", label: "月报" },
                ]}
              />
            </p>
            {d.periods ? (
              <div key={period} className="periods">
                {grid(
                  periods,
                  "billed lines estimate invoice delta incomplete differences unresolved missing_invoice missing_estimate",
                  (r) => (
                    <Button size="small" onClick={() => openLines(r.billed)}>
                      查看明细
                    </Button>
                  ),
                )}
              </div>
            ) : (
              <Alert type="warning" message="当前服务尚未提供完整周期汇总" />
            )}
            {selected && (
              <BillingLines
                key={period + selected}
                base={base}
                auth={auth}
                span={period}
                start={selected}
                close={() => openLines("")}
              />
            )}
            <details>
              <summary>最近 200 条账单明细</summary>
              {grid(
                d.invoices.map((r: Row) => ({ ...r, invoice: r.usd })),
                "billed model kind estimate invoice delta unresolved status",
              )}
            </details>
          </section>
          <section>
            <h2>待核费用 · 最近 200 条</h2>
            <p>
              仅允许审批已结束账期内单笔可核实的差额，其他情况继续保留冻结。
            </p>
            {grid(
              d.pending,
              "started model outcome pending open_count upstream_status check_reason id",
              restricted
                ? undefined
                : (r) => (
                    <Space>
                      <Link to={"/usage?trace=" + r.id}>定位请求</Link>
                      <Charge key={r.id} r={r} busy={busy} submit={review} />
                    </Space>
                  ),
            )}
          </section>
          <section>
            <div className="opline">
              <h2>费用归属 · 30 天</h2>
              {!restricted && <Link to="/access">管理归属 →</Link>}
            </div>
            {grid(
              d.costs,
              "department principal client_tag label key_id model calls amount unit_cost pending unresolved",
            )}
          </section>
          <section>
            <h2>审批记录</h2>
            {grid(d.accepted || [], "approved actor id usd note")}
          </section>
          <Advice d={d} />
          <section>
            <h2>Token 异常 · 近 30 天</h2>
            <p>
              同模型前 100 次用量至少有 20
              条，且本次超过均值两倍和均值加三倍标准差。最多显示最近 50 条。
            </p>
            {grid(
              d.anomalies || [],
              "created model tokens usual id",
              restricted
                ? undefined
                : (r) => <Link to={"/usage?trace=" + r.id}>查看请求</Link>,
            )}
          </section>
          <section>
            <h2>每日费用</h2>
            <p>每次成功成本按分组总费用除以成功次数计算。存在待核或没有成功请求时留空。</p>
            {grid(d.daily, "billed amount baseline unresolved")}
          </section>
        </>
      )}
      {area === "access" && (
        <>
          <section>
            <h2>密钥归属</h2>
            <p>
              归属用于费用统计。变更会影响历史费用分组，保持原有项目访问权限。
            </p>
            {grid(
              d.owners,
              "label id revoked department principal version",
              (r) => (
                <Button onClick={() => set(r)}>分配</Button>
              ),
            )}
          </section>
          <section>
            <h2>操作审计 · 最近 100 条</h2>
            {grid(d.history, "version created actor action target")}
          </section>
        </>
      )}
      {area === "incidents" && (
        <>
          {d.diagnostics && <Diagnostics rows={d.diagnostics}/>}
          <section>
            <h2>当前告警</h2>
            <p>监控规则覆盖本机集群。认领记录归属当前项目。</p>
            {d.alerts
              .filter((a: Row) => a.state !== "inactive")
              .map((a: Row) => (
                <div key={a.name} className="opline">
                  {a.summary}
                  <Button
                    disabled={
                      busy ||
                      d.incidents.some(
                        (r: Row) => r.stage === "ACK" && r.rule === a.name,
                      )
                    }
                    onClick={() =>
                      save({ rule: a.name, id: crypto.randomUUID() })
                    }
                  >
                    认领
                  </Button>
                </div>
              ))}
            {d.alerts.every((a: Row) => a.state === "inactive") && (
              <Tag color="green">暂无活动告警</Tag>
            )}
          </section>
          <section>
            <h2>事件记录</h2>
            <p>
              最近 {closed.length} 条已关闭事件从认领到关闭平均耗时{" "}
              {closed.length
                ? Math.round(
                    closed.reduce((s: number, r: Row) => s + r.seconds, 0) /
                      closed.length,
                  ) + " 秒"
                : "—"}
            </p>
            {grid(
              d.incidents,
              "rule actor stage opened seconds resolution",
              (r) =>
                r.stage === "ACK" && (
                  <Button onClick={() => set({ id: r.id, resolution: "" })}>
                    关闭事件
                  </Button>
                ),
            )}
          </section>
          <section>
            <h2>异常批次</h2>
            <p>出站结果未知时禁止自动重试，请先核对账本。</p>
            {grid(d.dead, "id failed uncertain")}
          </section>
        </>
      )}
      <Modal
        title={area === "access" ? "分配费用归属" : "关闭事件"}
        open={!!edit}
        confirmLoading={busy}
        onCancel={() => set(undefined)}
        onOk={() => edit && save(edit)}
        okButtonProps={{
          disabled:
            area === "access"
              ? !(edit?.principal?.trim() && edit?.department?.trim())
              : !edit?.resolution?.trim(),
        }}
      >
        {area === "access" ? (
          <Space direction="vertical">
            <Input
              placeholder="部门"
              maxLength={60}
              value={edit?.department || ""}
              onChange={(e) => set({ ...edit, department: e.target.value })}
            />
            <Input
              placeholder="负责人"
              maxLength={60}
              value={edit?.principal || ""}
              onChange={(e) => set({ ...edit, principal: e.target.value })}
            />
          </Space>
        ) : (
          <Input.TextArea
            placeholder="处理记录"
            maxLength={300}
            value={edit?.resolution}
            onChange={(e) => set({ ...edit, resolution: e.target.value })}
          />
        )}
      </Modal>
    </div>
  );
}
