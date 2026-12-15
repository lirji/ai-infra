import React, { useEffect, useRef, useState } from "react";
import { Button, Input, Space, Tag, Typography } from "antd";

const states: Record<string, string> = {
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
  return code ? reasons[code] : "默认路由";
}
type Item = {
  state: string;
  attempts: number;
  text?: string;
  error?: string;
  revision?: string;
  cache?: string;
  reason?: string;
  request_id?: string;
};
type Result = { id: string; done: boolean; items: Item[] };

export function Batch({
  token,
  p,
  ready,
  paid,
  auto,
  cache,
}: {
  token: string;
  p: number;
  ready: boolean;
  paid: boolean;
  auto: boolean;
  cache: boolean;
}) {
  const [prompts, setPrompts] = useState(
    "什么是语义缓存？\n语义缓存是什么意思？",
  );
  const [batch, setBatch] = useState<Result>();
  const [id, setId] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const idem = useRef({ body: "", key: "" });
  const seq = useRef(0);
  const lines = prompts
    .split("\n")
    .map((x) => x.trim())
    .filter(Boolean);
  useEffect(() => {
    setBatch(undefined);
    setError("");
    idem.current = { body: "", key: "" };
    setBusy(false);
    return () => {
      seq.current++;
    };
  }, [token, p]);
  async function request(method: string, target = "") {
    const serial = ++seq.current;
    setBusy(true);
    setError("");
    const body = JSON.stringify({
      prompts: lines,
      max_tokens: paid ? 32 : 128,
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
        signal: AbortSignal.timeout(12000),
      });
      const data = await res.json();
      if (serial !== seq.current) return;
      if (!res.ok) throw Error(data.error?.code || String(res.status));
      if (method === "POST") idem.current = { body: "", key: "" };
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
    const timer = setTimeout(() => request("GET", batch.id), 900);
    return () => clearTimeout(timer);
  }, [batch, busy, error, token]);
  const pending = batch && !batch.done;
  return (
    <div style={{ marginTop: 18, overflowWrap: "anywhere" }}>
      <p>
        每行一个任务，最多 16 条。输入与结果在本机加密保留 24
        小时。取消只影响排队项。
      </p>
      <Input.TextArea
        aria-label="批量提示词"
        rows={4}
        value={prompts}
        onChange={(e) => setPrompts(e.target.value)}
      />
      <Space wrap style={{ margin: "14px 0" }}>
        <Button
          type="primary"
          disabled={
            !ready ||
            !token ||
            busy ||
            !!pending ||
            !lines.length ||
            lines.length > 16
          }
          onClick={() => request("POST")}
        >
          提交批次（{lines.length}）
        </Button>
        {pending && (
          <Button disabled={busy} onClick={() => request("DELETE", batch.id)}>
            取消排队项
          </Button>
        )}
      </Space>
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
      {error && <p role="alert">{error}</p>}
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
              {t.revision && (
                <small>
                  v{t.revision} · {reason(t.reason || null)} · 第 {t.attempts}{" "}
                  次{t.cache === "hit" ? " · 缓存命中" : ""}
                </small>
              )}
              <div style={{ whiteSpace: "pre-wrap", marginTop: 8 }}>
                {t.text || t.error}
              </div>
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
