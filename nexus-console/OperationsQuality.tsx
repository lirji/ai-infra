import {useState} from "react";
import {useQuery,skipToken} from "@tanstack/react-query";
import {Alert,Select,Spin} from "antd";
import {grid,money,type Row} from "./OperationsTable";

export default function Quality({ d, path, base }: { d: Row; path: string; base: string }) {
  const report = JSON.parse(d.result);
  const rows: Row[] = report.rows || [];
  const [gap, change] = useState(2),
    [a, first] = useState(0),
    [b, second] = useState(1);
  // 同页 Platform 负责获取和刷新，提示词对照仅订阅同一份快照。
  const snapshot=useQuery<{prompts:Row[]}>({queryKey:["platform",base],queryFn:skipToken});
  if(path==="/prompts"&&snapshot.isError)return <Alert type="warning" message="提示词快照读取失败"/>;
  if(path==="/prompts"&&!snapshot.data)return <Spin/>;
  const prompts=snapshot.data?.prompts??[];
  if (path === "/prompts")
    return (
      <section>
        <h2>提示词对照</h2>
        <div className="pairs">
          {[a, b].map((x, i) => (
            <div key={i}>
              <Select
                aria-label={i ? "版本 B" : "版本 A"}
                value={prompts[x]?.version}
                onChange={(v) =>
                  (i ? second : first)(
                    prompts.findIndex((p) => p.version === v),
                  )
                }
                options={prompts.map((p) => ({
                  value: p.version,
                  label: "v" + p.version,
                }))}
                placeholder="选择版本"
              />
              <pre>
                {prompts[x]?.body.split("\n").map((line: string, j: number) => (
                  <div
                    key={j}
                    style={{
                      background:
                        line === prompts[i ? a : b]?.body.split("\n")[j]
                          ? "transparent"
                          : i
                            ? "#def5eb"
                            : "#ffeadf",
                    }}
                  >
                    {line}
                  </div>
                ))}
              </pre>
            </div>
          ))}
        </div>
        <p>着色表示同一行内容不同。以下为实际分流记录，费用为已计价部分。</p>
        {grid(d.versions, "prompt model calls errors ms usd")}
      </section>
    );
  if (!rows.length) return <Alert message="该项目尚无万题评测报告" />;
  const full = rows.filter((r) => r.model === "gpt-4.1");
  const replay = full.map((x) => {
    const y = rows.find(
      (r) => r.model === "gpt-4.1-mini" && r.category === x.category,
    );
    if (!y || !x.total || x.total !== y.total || y.usd == null || x.usd == null || y.usd >= x.usd) return x;
    return (100 * (x.correct - y.correct)) / x.total <= gap &&
      y.failed === 0 &&
      y.priced * 20 === y.total
      ? y
      : x;
  });
  const sum = (list: Row[], key: string) =>
    list.reduce((s, r) => s + r[key], 0);
  return (
    <section>
      <h2>
        万题实测 · OpenAI · {report.suite === "field" ? "独立挑战集" : "基础集"}
      </h2>
      {report.suite === "field" && (
        <p>
          包含 1,000
          条内部去标识推理记录。语义集沿用旧版，分数不与基础集直接比较。
        </p>
      )}
      <p>
        9,000 道生成题，每包 20 题。失败和格式错误均计错。另有{" "}
        {report.cache.total} 对语义样本，命中 {report.cache.hits} / 500，误命中{" "}
        {report.cache.falseHits} / 500。
      </p>
      <div className="pairs">
        {[full, rows.filter((r) => !full.includes(r))].map((list) => (
          <div key={list[0].model}>
            <b>
              {list[0].model}　{(100*sum(list, "correct") / sum(list,"total")).toFixed(2)}%
            </b>
            <p>
              {sum(list, "correct")} 题正确 · 已估 {money(sum(list, "usd"))} ·{" "}
              {sum(list,"total")/20 - sum(list, "priced")} 包待核
            </p>
            {list.map((r) => (
              <div className="rank" key={r.category}>
                <span>{r.category}</span>
                <meter max={r.total} value={r.correct} />
                <span>{((100 * r.correct) / r.total).toFixed(1)}%</span>
              </div>
            ))}
          </div>
        ))}
      </div>
      {path === "/routing" ? (
        <>
          <h3>按题型回放</h3>
          <label>
            允许准确率降低 {gap} 个百分点　
            <input
              type="range"
              min="0"
              max="15"
              value={gap}
              onChange={(e) => change(+e.target.value)}
            />
          </label>
          <p>
            回放正确率 {(100*sum(replay, "correct") / sum(replay,"total")).toFixed(2)}% · 已估{" "}
            {money(sum(replay, "usd"))}。仅在 mini
            费用更低、全部计价且无请求失败时允许切换。调整仅影响本页。
          </p>
          {grid(replay, "category model correct total p95 usd")}
          <h3>线上决策 · 24 小时</h3>
          {grid(d.routes, "category model proposed reason calls errors ms usd")}
        </>
      ) : (
        <details>
          <summary>查看题型明细与题库指纹</summary>
          <p>{report.digest}</p>
          {grid(
            rows,
            "category model total correct invalid failed p95 priced usd",
          )}
        </details>
      )}
    </section>
  );
}
