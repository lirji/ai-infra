import { useState } from "react";
import { Button, Radio, Space, Tag } from "antd";
import cases from "./open-20261215.json";

const variants = ["mini", "full", "auto"] as const;
const names = { mini: "GPT-4.1 mini", full: "GPT-4.1", auto: "智能路由" };
// 对明确的输出契约独立核验。缺少可判定约束的题仍留给评审人。
function checks(index: number, answer: string): string[] {
  if (index === 4) {
    try {
      const value = JSON.parse(answer);
      if (
        value?.team !== "蓝队" ||
        value?.deadline !== "下周二前" ||
        value?.owner !== null ||
        Object.keys(value).length !== 3
      )
        return ["字段或类型不符"];
    } catch {
      return ["不是纯 JSON"];
    }
  }
  if (index === 6 && Array.from(answer.trim()).length > 40)
    return ["超过 40 字"];
  return [];
}
const samples = cases.flatMap((item, i) =>
  variants.map((k) => ({
    id: i + "-" + k,
    failures: checks(i, item[k].answer),
    question: item.question,
    rubric: item.rubric,
    category: item.category,
    strategy: names[k],
    ...item[k],
    a: item.forward.scores[k],
    b: item.reverse.scores[k],
  })),
);
function shuffle() {
  const list = samples.slice();
  for (let i = list.length - 1; i > 0; i--) {
    const n = Math.floor(Math.random() * (i + 1));
    [list[i], list[n]] = [list[n], list[i]];
  }
  return list;
}

// 评审草稿只存本页内存，匿名顺序在一次评审期间保持稳定。
export function Review() {
  const [order] = useState(shuffle);
  const [grades, grade] = useState<Record<string, number>>({});
  const [index, show] = useState(0);
  const [active, toggle] = useState(false);
  const [revealed, reveal] = useState(false);
  const row = order[index];
  const complete = Object.keys(grades).length;
  function download() {
    const report = order.map((x, i) => ({
      position: i + 1,
      answer: x.answer,
      score: grades[x.id] ?? null,
      question: x.question,
      ...(revealed
        ? {
            sample: x.id,
            model: x.model,
            strategy: x.strategy,
            failures: x.failures,
            forward: x.a,
            reverse: x.b,
          }
        : {}),
    }));
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob([JSON.stringify({ suite: "open-20261215", report }, null, 2)], {
        type: "application/json",
      }),
    );
    a.download = "open-20261215-review.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  return (
    <section className="review">
      <h2>开放题盲评 · 2026-12-15</h2>
      <p>
        固定公开样本，8 道题各 3 份真实回答。GPT-4.1 正序和逆序各评一次，
        {samples.filter((x) => x.a !== x.b).length} 份判分不一致。JSON
        和字数检查发现 {samples.filter((x) => x.failures.length).length}{" "}
        份格式不符。人工评分仅保留在当前页，离开前请导出。
      </p>
      <Button onClick={() => toggle(!active)}>
        {active ? "收起盲评" : "开始盲评"}
      </Button>
      {active && (
        <>
          <p>
            第 {index + 1} / {order.length} 份　已评 {complete} 份　
            <Tag>{row.category}</Tag>
          </p>
          <b>{row.question}</b>
          <p>评分要点　{row.rubric}</p>
          <pre>{row.answer}</pre>
          <Radio.Group
            disabled={revealed}
            value={grades[row.id]}
            onChange={(e) => grade({ ...grades, [row.id]: e.target.value })}
          >
            {["0 错误", "1 部分正确", "2 完整正确"].map((label, i) => (
              <Radio key={i} value={i}>
                {label}
              </Radio>
            ))}
          </Radio.Group>
          {revealed && (
            <>
              <p>
                {row.strategy} · {row.model} · 模型评分 {row.a} / {row.b} ·{" "}
                {row.ms} ms
              </p>
              {row.failures.map((reason) => (
                <Tag key={reason} color="red">
                  {reason}
                </Tag>
              ))}
              {variants.map((k) => (
                <p key={k}>
                  {names[k]}　双序总分{" "}
                  {cases.reduce(
                    (s, x) => s + x.forward.scores[k] + x.reverse.scores[k],
                    0,
                  )}
                  /32　生成估算 $
                  {cases.reduce((s, x) => s + x[k].usd, 0).toFixed(7)}
                </p>
              ))}
            </>
          )}
          <div>
            <Space wrap>
              <Button disabled={!index} onClick={() => show(index - 1)}>
                上一份
              </Button>
              <Button
                disabled={index === order.length - 1}
                onClick={() => show(index + 1)}
              >
                下一份
              </Button>
              <Button disabled={!complete} onClick={download}>
                导出评分
              </Button>
              <Button
                disabled={complete !== order.length || revealed}
                onClick={() => reveal(true)}
              >
                锁定并揭晓
              </Button>
            </Space>
          </div>
        </>
      )}
    </section>
  );
}
