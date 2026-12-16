import {clients} from "./Clients";
import { localEndpoint } from "./endpoints";
import { useState } from "react";
import {
  App,
  Alert,
  Button,
  Input,
  Form,
  InputNumber,
  Modal,
  Switch,
  Tag,
  Table,
  Space,
  Select,
  Spin,
  Popconfirm,
} from "antd";
import { useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import axios from "axios";
import { Economics } from "./Economics";
import "./studio.css";
type Row = Record<string, any>;
const pages: Record<string, [string, string, string, string]> = {
  "/profiles": [
    "profiles",
    "模型能力与生命周期",
    "provider model stage enabled streaming ceiling input_usd output_usd version changed",
    "这里的开关只收紧平台能力。尚未配置的部署沿用现有上限，价格为每百万 Token 的美元数。",
  ],
  "/tickets": [
    "tickets",
    "最近 100 个准入请求",
    "created request label model outcome",
    "仅含启用治理或幂等键的请求。待确认时请先查账，避免重复调用。",
  ],
  "/events": [
    "events",
    "最近 100 个投递回执",
    "seq topic reference created delivered lag_ms",
    "记录启用事件投递后的用量、核账和策略变更。仅供追踪，不参与计费。",
  ],
  "/changes": [
    "changes",
    "最近 100 次项目变更",
    "created version action actor reference",
    "按北京时间显示，版本可与路由和告警记录对照。",
  ],
  "/expiry": [
    "expiry",
    "凭证有效期",
    "label issued_by stage expires",
    "优先列出即将过期的有效凭证，最多 100 条。轮换前先检查依赖应用。",
  ],
  "/trace": [
    "trace/search",
    "请求与链路",
    "created request trace_id outcome node model category reason queue_ms admission_ms header_ms first_ms duration_ms upstream_status",
    "输入完整请求号或 Trace ID 精确检索。默认显示最近 100 笔已入账请求，耗时单位为毫秒。",
  ],
  "/forecast": [
    "daily",
    "按日费用",
    "day calls unresolved usd inputs outputs",
    "UTC 日，未知费用单列。",
  ],
  "/reliability": [
    "daily",
    "每日表现",
    "day calls succeeded p95 p99 first_ms",
    "耗时单位为毫秒。",
  ],
  "/quality": [
    "quality",
    "成对评测趋势",
    "created category model total correct invalid accuracy delta reference",
    "最近 320 条记录。按相同模型和题型与前一批比较，变化单位为百分点。无效批次不计算变化。",
  ],
  "/savings": [
    "savings",
    "近 30 天缓存收益",
    "model category calls errors hits saved embeddings unresolved net",
    "净额试算仅从缓存毛节约中扣除可识别的在线向量费用。离线建库及运维成本未计入。",
  ],
  "/compare": ["templates", "模板版本对比", "", "最近 60 版，只读比较。"],
};
const labels: Record<string, string> = {
  created: "时间",
  model: "模型",
  provider: "渠道",
  stage: "状态",
  enabled: "启用",
  streaming: "允许流式",
  ceiling: "上下文上限",
  input_usd: "输入单价",
  output_usd: "输出单价",
  version: "版本",
  changed: "修改时间",
  request: "请求编号",
  trace_id: "Trace ID",
  label: "凭证",
  outcome: "结果",
  seq: "事件号",
  topic: "事件",
  reference: "关联编号",
  delivered: "投递时间",
  lag_ms: "投递延迟 ms",
  issued_by: "签发人",
  expires: "到期时间",
  actor: "操作人",
  action: "动作",
  node: "网关",
  category: "题型",
  reason: "路由依据",
  queue_ms: "排队",
  admission_ms: "准入",
  header_ms: "响应头",
  first_ms: "首字",
  duration_ms: "总耗时",
  upstream_status: "上游状态",
  day: "UTC 日期",
  calls: "请求",
  succeeded: "成功",
  p95: "P95",
  p99: "P99",
  inputs: "输入 Token",
  outputs: "输出 Token",
  usd: "已估 USD",
  unresolved: "用量或费用待核",
  total: "题数",
  correct: "正确",
  invalid: "无效包",
  accuracy: "正确率 %",
  delta: "变化",
  errors: "错误",
  hits: "复用",
  saved: "毛节约 USD",
  embeddings: "向量 Token",
  net: "净额 USD",
};
function download(name: string, text: string) {
  const url = URL.createObjectURL(
    new Blob([text], { type: "text/plain;charset=utf-8" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function Compare({ items }: { items: Row[] }) {
  const [a, A] = useState(0),
    [b, B] = useState(1);
  if (items.length < 2)
    return (
      <Alert
        type="info"
        message={<Link to="/templates">请先在模板库保存至少两个版本</Link>}
      />
    );
  const options = items.map((x, i) => ({
    label: x.name + " · v" + x.version,
    value: i,
  }));
  const old = (items[a] ?? items[0]).body.split("\n"),
    next = (items[b] ?? items[1]).body.split("\n");
  return (
    <>
      <Space wrap>
        <Select
          aria-label="基准版本"
          value={a}
          onChange={A}
          options={options}
        />
        <Select
          aria-label="对照版本"
          value={b}
          onChange={B}
          options={options}
        />
      </Space>
      <p>按行号对照，左侧为基准。高亮标记内容不同的行。</p>
      {Array.from({ length: Math.max(old.length, next.length) }, (_, i) => (
        <div key={i} className="split">
          <pre>
            {i + 1} {old[i] ?? "—"}
          </pre>
          <pre>
            {old[i] !== next[i] ? (
              <mark>{next[i] ?? "（删除）"}</mark>
            ) : (
              next[i]
            )}
          </pre>
        </div>
      ))}
    </>
  );
}
function display(k: string, v: any) {
  if (v == null) return "—";
  if (typeof v === "boolean")
    return <Tag color={v ? "green" : "default"}>{v ? "是" : "否"}</Tag>;
  if (["created", "delivered", "expires", "changed"].includes(k))
    return new Date(v).toLocaleString("zh-CN", {
      timeZone: "Asia/Shanghai",
      hour12: false,
    });
  if (["usd", "saved", "net"].includes(k)) return Number(v).toFixed(9);
  if (k === "delta")
    return <Tag color={v < 0 ? "red" : v > 0 ? "green" : "default"}>{v}</Tag>;
  if (k === "topic")
    return ({ CHANGE: "变更", USAGE: "用量", CHARGE: "核账" } as Row)[v] || v;
  return String(v);
}
function Developer() {
  const source = `import json, os, urllib.request

def chat(text, request_key):
    body = {"model": "nexus-chat", "messages": [{"role":"user","content":text}], "max_tokens":128}
    headers = {"Authorization":"Bearer "+os.environ["NEXUS_KEY"],
               "Content-Type":"application/json","Idempotency-Key":request_key,
               "X-Expected-Project":os.environ["NEXUS_PROJECT"]}
    req = urllib.request.Request("${localEndpoint("20")}/v1/chat/completions",
                                 json.dumps(body).encode(), headers)
    with urllib.request.urlopen(req,timeout=35) as res:
        return res.headers.get("X-Request-Id"), json.load(res)

def status(request_key):
    headers = {"Authorization":"Bearer "+os.environ["NEXUS_KEY"],
               "X-Expected-Project":os.environ["NEXUS_PROJECT"],
               "Idempotency-Key":request_key}
    req = urllib.request.Request("${localEndpoint("20")}/v1/requests/by-key",headers=headers)
    with urllib.request.urlopen(req,timeout=10) as res:
        return json.load(res)
`;
  return (
    <section>
      <h2>Python 接入模块</h2>
      <p>
        面向本机 OpenAI 工作区。设置 NEXUS_KEY 和 NEXUS_PROJECT，调用 chat
        时为每个业务请求传入唯一键。调用会产生费用。超时请用 status
        和原键核对请求状态，模块不会重试。
      </p>
      <Button onClick={() => download("nexus_client.py", source)}>
        下载 Python 模块
      </Button>
      <p>Node.js 18 及以上、Go 1.18 及以上、Java 11 及以上（需 Jackson Databind）。均支持提交与按幂等键查回执。</p><Space wrap>{Object.entries(clients).map(([file,body])=><Button key={file} onClick={()=>download(file,body)}>下载 {file}</Button>)}</Space><pre>{source}</pre>
      <Link to="/developer">查看接入指南</Link>
    </section>
  );
}
export default function Evolution({
  path,
  base,
  auth,
  live,
}: {
  path: string;
  base: string;
  auth: string;
  live: boolean;
}) {
  const [params, setParams] = useSearchParams(),
    search = path === "/trace" ? params.get("id") || "" : "";
  const [editing, edit] = useState<Row>(),
    [busy, lock] = useState(false),
    [price, rate] = useState<number | null>(null);
  const { message } = App.useApp();
  const [source, title, keys, hint] = pages[path] || [];
  const headers = { Authorization: auth, "X-Nexus": "console" };
  const endpoint = base + "/governance/";
  const q = useQuery({
    queryKey: ["evolution", base, source, search],
    enabled: !!source,
    refetchOnWindowFocus: false,
    staleTime: 0,
    queryFn: async ({ signal }) =>
      (
        await axios.get(endpoint + source, {
          headers,
          signal,
          params: search ? { search } : undefined,
          timeout: 10000,
        })
      ).data,
  });
  async function save(fields: Row) {
    if (!editing || busy) return;
    lock(true);
    try {
      await axios.post(
        endpoint + "profiles",
        { deployment: editing.deployment, version: editing.version, ...fields },
        { headers, timeout: 10000 },
      );
      edit(undefined);
      message.success("已保存，网关将在快照更新后应用");
      await q.refetch();
    } catch (e) {
      message.error(
        axios.isAxiosError(e) && e.response?.status === 409
          ? "版本冲突，请核对最新配置"
          : "未确认写入结果，请核对变更记录",
      );
    } finally {
      lock(false);
    }
  }
  function render() {
    if (path === "/sdk") return <Developer />;
    if (path === "/tco") return <Economics path={path} rows={[]} />;
    const trace =
      path === "/trace" ? (
        <Input.Search
          key={search}
          aria-label="请求或链路编号"
          allowClear
          defaultValue={search}
          placeholder="请求 UUID 或 32 位 Trace ID"
          onSearch={(v) => {
            v = v.trim();
            if (
              v &&
              !/^(?:[a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})$/i.test(
                v,
              )
            ) {
              message.error("请输入完整编号");
              return;
            }
            setParams(v ? { id: v } : {});
          }}
          enterButton="查询"
        />
      ) : null;
    if (q.isError)
      return (
        <section>
          {trace}
          <Alert
            type="error"
            message="项目数据读取失败"
            action={<Button onClick={() => q.refetch()}>重试</Button>}
          />
        </section>
      );
    if (!q.data) return <Spin />;
    let rows: Row[] = path === "/events" ? q.data.recent : q.data;
    if (path === "/profiles" && live)
      rows = rows.filter((x) => x.provider === "openai");
    if (path === "/savings")
      rows = rows.map((x) => ({
        ...x,
        net:
          x.unresolved || price == null || x.saved == null
            ? null
            : Number(x.saved) - (Number(x.embeddings || 0) * price) / 1e6,
      }));
    if (path === "/quality")
      rows = rows.map((x, i) => {
        const prev = rows
          .slice(i + 1)
          .find((v) => v.model === x.model && v.category === x.category);
        return {
          ...x,
          delta:
            prev &&
            !prev.invalid &&
            !x.invalid &&
            prev.accuracy != null &&
            x.accuracy != null
              ? Number((x.accuracy - prev.accuracy).toFixed(2))
              : null,
        };
      });
    const columns: any[] = keys.split(" ").map((k) => ({
      title:
        path === "/reliability" && k === "first_ms" ? "首字 P95" : labels[k],
      dataIndex: k,
      render: (v: any) => display(k, v),
      sorter: (a: Row, b: Row) =>
        typeof a[k] === "number"
          ? a[k] - b[k]
          : String(a[k]).localeCompare(String(b[k])),
    }));
    if (path === "/profiles")
      columns.unshift({
        title: "操作",
        render: (_: any, r: Row) => (
          <Button size="small" onClick={() => edit(r)}>
            编辑限制
          </Button>
        ),
      });
    if (path === "/tickets" || path === "/trace" || path === "/events")
      columns.unshift({
        title: "定位",
        render: (_: any, r: Row) =>
          path === "/trace" ? (
            <Link to={"/usage?trace=" + r.request}>用量</Link>
          ) : r.topic === "CHANGE" ? (
            <Link to="/changes">变更</Link>
          ) : (
            <Link to={"/trace?id=" + (r.request || r.reference)}>链路</Link>
          ),
      });
    return (
      <section>
        {["/forecast", "/reliability"].includes(path) && (
          <Economics rows={rows as any} path={path} />
        )}
        <div className="line">
          <h2>{title}</h2>
          <Space wrap>
            <Button loading={q.isFetching} onClick={() => q.refetch()}>
              刷新
            </Button>
            {keys && (
              <Button
                disabled={!rows.length}
                onClick={() =>
                  download(
                    source.replace("/", "-") + ".json",
                    JSON.stringify(rows, null, 2),
                  )
                }
              >
                导出本次结果
              </Button>
            )}
          </Space>
        </div>
        <p>{hint}</p>
        {trace}
        {path === "/events" && (
          <Alert
            type={q.data.queue.waiting ? "warning" : "success"}
            message={
              "待投递 " +
              q.data.queue.waiting +
              " 条 · 最早等待 " +
              q.data.queue.age +
              " 秒"
            }
          />
        )}
        {path === "/expiry" && <Link to="/keys">管理访问密钥</Link>}
        {path === "/savings" && (
          <label>
            向量单价 USD / 百万 Token
            <InputNumber
              min={0}
              value={price}
              onChange={rate}
              placeholder="输入有效单价后试算"
            />
          </label>
        )}
        {path === "/compare" ? (
          <Compare items={rows} />
        ) : (
          <Table
            size="small"
            scroll={{ x: "max-content" }}
            rowKey={(_, i) => String(i)}
            pagination={{
              pageSize: 10,
              showSizeChanger: false,
              hideOnSinglePage: true,
            }}
            dataSource={rows}
            columns={columns}
            locale={{ emptyText: "当前范围无记录" }}
          />
        )}
      </section>
    );
  }
  return (
    <div className="studio" data-evolution={path}>
      {render()}
      {editing && (
        <Modal
          open
          title={editing.model + " · 能力限制"}
          footer={null}
          closable={!busy}
          maskClosable={false}
          onCancel={() => !busy && edit(undefined)}
        >
          <Form
            layout="vertical"
            initialValues={{
              limit: editing.ceiling,
              streaming: editing.streaming,
              enabled: editing.enabled,
            }}
            onFinish={save}
          >
            <Form.Item
              label="上下文上限（含预留输出）"
              name="limit"
              rules={[
                { required: true, type: "integer", min: 1, max: 10000000 },
              ]}
            >
              <InputNumber min={1} max={10000000} precision={0} />
            </Form.Item>
            <Form.Item
              label="允许流式"
              name="streaming"
              valuePropName="checked"
            >
              <Switch />
            </Form.Item>
            <Form.Item label="允许使用" name="enabled" valuePropName="checked">
              <Switch />
            </Form.Item>
            <p>
              按平台分词器估算。停用当前模型可能拒绝项目请求，不会自动切换模型。
            </p>
            <Form.Item noStyle shouldUpdate>
              {({ submit }) => (
                <Popconfirm title="确认更新该部署限制？" onConfirm={submit}>
                  <Button type="primary" loading={busy}>
                    保存限制
                  </Button>
                </Popconfirm>
              )}
            </Form.Item>
          </Form>
        </Modal>
      )}
    </div>
  );
}
