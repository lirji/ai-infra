import {why} from "./RoutingReason";
import React, { useEffect, useRef, useState } from "react";
import { Popconfirm, Checkbox, Button, Input, Space, Tag, Typography } from "antd";

const states: Record<string, string> = {
  leased:"节点已领取",
  queued: "排队中",
  running: "推理中",
  succeeded: "已完成",
  failed: "失败",
  unknown: "结果未知",
  cancelled: "已取消",
};
const reasons: Record<string, string> = {
  fixed: "固定版本",
  complex: "复杂任务",
  economy: "低成本",
  latency: "延迟优先",
};
export function reason(code: string | null) {
  return code ? reasons[code] || why(code) : "默认路由";
}
type Item = {
 replayable?:boolean;
  worker?:string;
  state: string;
  attempts: number;
  text?: string;
  error?: string;
  revision?: string;
  cache?: string;
  reason?: string;
  request_id?: string;
};
type Summary = {
  id: string;
  created: number;
  total: number;
  finished: number;
  succeeded: number;
  unknown: number;
};
type Result = { id: string; done: boolean; items: Item[] };

export function Batch({
  token,
  p,
  ready,
  live,
  paid,
  auto,
  cache,
}: {
  token: string;
  p: number;
  ready: boolean;
  live: boolean;
  paid: boolean;
  auto: boolean;
  cache: boolean;
}) {
  const [prompts, setPrompts] = useState(
    "什么是语义缓存？\n语义缓存是什么意思？",
  );
  const [recent, setRecent] = useState<Summary[]>();
  const [batch, setBatch] = useState<Result>();
  const [id, setId] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [urgent,prioritize]=useState(false);
  const idem = useRef({ body: "", key: "" });
  const seq = useRef(0);
  const reading = useRef<AbortController | null>(null);
  const lines = prompts
    .split("\n")
    .map((x) => x.trim())
    .filter(Boolean);
  useEffect(() => {
    setBatch(undefined);
    setId("");
    setRecent(undefined);
    setError("");
    idem.current = { body: "", key: "" };
    setBusy(false);
    return () => {
      seq.current++;
      reading.current?.abort();
    };
  }, [token, p]);
  async function request(method: string, target = "", replay?:{index:number;attempt:string}) {
    const serial = ++seq.current;
    // 导航或新查询只取消旧的 GET。取消任务、提交和重放由服务端确认。
    reading.current?.abort();
    const read = reading.current = method==="GET" ? new AbortController() : null;
    const timeout = AbortSignal.timeout(12000);
    setBusy(true);
    setError("");
    const body = JSON.stringify(replay||{
      prompts: lines,
      ...(urgent?{priority:1}:{}),
      max_tokens: live ? 512 : paid ? 32 : 128,
      auto,
      cache,
    });
    if (method === "POST" && idem.current.body !== body)
      idem.current = { body, key: crypto.randomUUID() };
    try {
      const res = await fetch("/v1/batches" + (target ? "/" + target : ""), {
        method,
        headers: {
          Authorization: "Bearer " + token,
          "X-Expected-Project": String(p),
          "Content-Type": "application/json",
          "Idempotency-Key": idem.current.key,
        },
        body: method === "POST" ? body : undefined,
        signal: read ? AbortSignal.any([read.signal,timeout]) : timeout,
      });
      const data = await res.json();
      if (serial !== seq.current) return;
      if (!res.ok) throw Error(data.error?.code || String(res.status));
      if (method === "POST") idem.current = { body: "", key: "" };
      if (method === "GET" && !target) {
        setRecent(data.batches);
        return;
      }
      setRecent(undefined);
      setBatch(data);
      setId(data.id);
    } catch (e) {
      if (serial === seq.current)
        setError("请求未完成 · " + (e as Error).message);
    } finally {
      if (serial === seq.current) setBusy(false);
    }
  }
  useEffect(() => {
    if (!batch || batch.done || busy || error || !token) return;
    let timer:number|undefined;
    const schedule=()=>{
      window.clearTimeout(timer);
      if (!document.hidden) timer=window.setTimeout(()=>request("GET",batch.id),900);
    };
    schedule();
    document.addEventListener("visibilitychange",schedule);
    return ()=>{window.clearTimeout(timer);document.removeEventListener("visibilitychange",schedule)};

  }, [batch, busy, error, token]);
  const tooLong = lines.findIndex(
    (line) => new TextEncoder().encode(line).length > (paid && !live ? 512 : 2048),
  );
  const pending = batch && !batch.done;
  return (
    <div style={{ marginTop: 18, overflowWrap: "anywhere" }}>
      <p>
        每行一个任务，最多 16 条。输入与结果加密保留至少 24
        小时。未出站的排队项和已领取项均可取消，推理中的任务会继续执行。
      </p>
      <Input.TextArea
        aria-label="批量提示词"
        rows={4}
        value={prompts}
        onChange={(e) => setPrompts(e.target.value)}
      />
      {tooLong !== -1 && (
        <p role="alert">
          第 {tooLong + 1} 条超过 {paid && !live ? 512 : 2048} 字节，请缩短后提交。
        </p>
      )}
      {live && <p>每项单独调用 OpenAI，每项最多输出 512 Token。请先核对任务数量和预算。</p>}
      {paid && !live && (
        <p>
          OpenAI
          调试模式每次启动最多放行两次付费请求，与单次、流式请求共享。超出限制的条目会失败。
        </p>
      )}
      {live&&<Checkbox disabled={busy} checked={urgent} onChange={e=>prioritize(e.target.checked)}>优先调度</Checkbox>}
      <Space wrap style={{ margin: "14px 0" }}>
        <Button
          type="primary"
          disabled={
            !ready ||
            !token ||
            busy ||
            !!pending ||
            !lines.length ||
            tooLong !== -1 ||
            lines.length > 16
          }
          onClick={() => request("POST")}
        >
          提交批次（{lines.length}）
        </Button>
        <Button
          disabled={busy || !token || !!pending}
          onClick={() => request("GET")}
        >
          最近批次
        </Button>
        {pending && (
          <Button disabled={busy} onClick={() => request("DELETE", batch.id)}>
            取消未出站项
          </Button>
        )}
      </Space>
      {recent && (
        <div aria-label="批次历史">
          <p>
            {recent.length
              ? "当前密钥的批次 · 按创建时间倒序"
              : "当前密钥暂无保留的批次"}
          </p>
          {recent.map((row) => (
            <div
              key={row.id}
              style={{ padding: "10px 0", borderTop: "1px solid #e5eaf2" }}
            >
              <Space wrap>
                <Button
                  size="small"
                  disabled={busy}
                  onClick={() => request("GET", row.id)}
                >
                  查看 {row.id.slice(0, 8)}
                </Button>
                <small>
                  {new Date(row.created * 1000).toLocaleString("zh-CN")}
                </small>
                <span>
                  进度 {row.finished}/{row.total} · 成功 {row.succeeded}
                </span>
                {row.unknown > 0 && (
                  <Tag color="orange">未知 {row.unknown}</Tag>
                )}
              </Space>
            </div>
          ))}
        </div>
      )}
      <Space.Compact block>
        <Input
          placeholder="输入批次编号恢复查询"
          value={id}
          onChange={(e) => setId(e.target.value.trim())}
        />
        <Button
          disabled={busy || !token || !/^[a-f0-9]{64}$/.test(id)}
          onClick={() => request("GET", id)}
        >
          查询
        </Button>
      </Space.Compact>
      {error && <p role="alert">{error}
        {batch && <Button type="link" disabled={busy} onClick={()=>request("GET",batch.id)}>重新查询当前批次</Button>}
      </p>}
      {batch && (
        <>
          <p>
            {batch.done ? "批次已结束" : "正在处理"} ·{" "}
            <Typography.Text copyable style={{ wordBreak: "break-all" }}>
              {batch.id}
            </Typography.Text>
          </p>
          {batch.items.map((t, i) => (
            <div
              key={i}
              style={{ borderTop: "1px solid #e5eaf2", padding: "14px 0" }}
            >
              <Tag
                color={
                  t.state === "succeeded"
                    ? "green"
                    : t.state === "unknown"
                      ? "orange"
                      : "default"
                }
              >
                {i + 1} · {states[t.state]}
              </Tag>
              {t.worker&&<Tag>{t.worker}</Tag>}
              {t.revision && (
                <small>
                  v{t.revision} · {reason(t.reason || null)} · 第 {t.attempts}{" "}
                  次{t.cache === "hit" ? " · 缓存命中" : ""}
                </small>
              )}
              <div style={{ whiteSpace: "pre-wrap", marginTop: 8 }}>
                {t.state === "unknown"
                  ? "执行结果未知，请先按请求编号核对用量，避免重复计费。"
                  : t.error === "queue_expired" ? "排队超过 24 小时，任务未发送。请确认后重新提交。" : t.text || t.error}
              </div>
              {t.replayable&&t.request_id&&t.state==="failed"&&<Popconfirm title="只重投此条出站前失败的请求，成功后按实际用量计费" onConfirm={()=>request("POST",batch.id+"/replay",{index:i,attempt:t.request_id!})}><Button disabled={busy}>重投死信</Button></Popconfirm>}
              {t.request_id && (
                <Typography.Text type="secondary" copyable>
                  {t.request_id}
                </Typography.Text>
              )}
            </div>
          ))}
        </>
      )}
    </div>
  );
}
