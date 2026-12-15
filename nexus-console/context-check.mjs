// 通过同一压缩函数与真实网关比较，输入仅为固定公开事实。
import { autoContext } from "./context.ts";
import assert from "node:assert/strict";
const token = process.env.TEST_KEY;
assert(token);
const original = globalThis.fetch;
const receipts = [];
globalThis.fetch = async (path, options) => {
  const r = await original("http://127.0.0.1:19120" + path, options);
  if (!r.ok) throw Error("gateway " + r.status);
  receipts.push(r.headers.get("X-Request-Id"));
  return r;
};
async function answer(messages) {
  const r = await fetch("/v1/chat/completions", {
    method: "POST",
    headers: {
      Authorization: "Bearer " + token,
      "X-Expected-Project": "1",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ model: "nexus-chat", max_tokens: 64, messages }),
  });
  const data = await r.json();
  return data.choices[0].message.content.trim();
}
const results = [];
for (const [fact, question, value] of [
  ["我们定在14点举行会议。", "会议是几点？只给出数字", "14"],
  ["本次预算必须控制在731元以内。", "预算是多少元？只给出数字", "731"],
  ["包裹编号是QX84。", "包裹编号是什么？只给编号", "QX84"],
  ["行程原定上海，更新为成都。", "最终目的地？只给城市名", "成都"],
  ["展览不在二楼，在四楼。", "展览在几楼？只给阿拉伯数字", "4"],
  ["只允许蓝队提交报告。", "哪个队可以提交？只给队名", "蓝队"],
]) {
  const messages = [];
  const history = [
    "正在整理本周的会议纪要。",
    "文档需要统一格式。",
    fact,
    "项目讨论按议题有序开展。",
    "下一步整理所有资料。",
    "今天的笔记可以归档了。",
    "后续安排待定。",
  ];
  for (const [i, content] of history.entries()) {
    messages.push(
      { role: "user", content },
      {
        role: "assistant",
        content:
          "已记录。" +
          ("关于第" + (i + 1) + "项的细节暂不展开，后面有需要再补充。").repeat(
            5,
          ),
      },
    );
  }
  messages.push({ role: "user", content: question });
  const base = await answer(messages);
  const result = await autoContext(
    messages,
    512,
    token,
    AbortSignal.timeout(35000),
  );
  assert(result.removed > 0 && result.after <= 512);
  const compressed = await answer(result.messages);
  results.push({
    question,
    baseline: base === value,
    compressed: compressed === value,
    before: result.before,
    after: result.after,
  });
}
console.log(JSON.stringify({ results, receipts }));
