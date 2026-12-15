import { useState } from "react";
import { Alert, Button, Select, Table, Tag } from "antd";
import initial from "./holdout-20261215.json";
import repeat from "./repeat-20261215.json";

const options = [
  { value: "first", label: "首次独立测试" },
  { value: "repeat", label: "调整后同题复测" },
];
const variants = ["mini", "full", "auto"] as const;
const names = { mini: "GPT-4.1 mini", full: "GPT-4.1", auto: "智能路由" };
export function Quality() {
  const [round, select] = useState("first");
  const [expanded, toggle] = useState(false);
  const rows = round === "first" ? initial : repeat;
  const stats = variants.map((key) => ({
    key,
    name: names[key],
    passed: rows.filter((r) => r[key].pass).length,
    usd: rows.reduce((n, r) => n + r[key].usd, 0),
  }));
  const regressions = rows.filter((x) => x.full.pass && !x.auto.pass);
  const disagreements = rows.filter((x) => x.category !== x.auto.classified);
  const wrong = rows.filter((x) => !x.auto.pass);
  const blocked =
    regressions.length > 0 ||
    disagreements.length > 0 ||
    stats[2].usd >= stats[1].usd;
  return (
    <section className="review">
      <h2>自动路由复核 · 12 题</h2>
      <Select
        aria-label="复核轮次"
        value={round}
        options={options}
        onChange={select}
      />
      <Alert
        type={blocked ? "warning" : "info"}
        message={
          blocked
            ? "保持观察，未达到扩大流量的建议条件"
            : "满足本组对比条件，仍需新题复核"
        }
        description={
          "较完整模型新增错误 " +
          regressions.length +
          " 题，分类不符 " +
          disagreements.length +
          " 题。智能路由共错 " +
          wrong.length +
          " 题。"
        }
      />
      <p>
        固定样本，逐题独立调用。严格比较整数或
        JSON，额外文字也会判错。建议条件为分类全部正确、没有新增错误且生成估算下降。报告不会改变在线策略。
      </p>
      <Table
        size="small"
        dataSource={stats}
        pagination={false}
        scroll={{ x: 440 }}
        columns={[
          { title: "路径", dataIndex: "name" },
          {
            title: "通过",
            dataIndex: "passed",
            render: (v) => v + " / " + rows.length,
          },
          {
            title: "生成估算",
            dataIndex: "usd",
            render: (v) => "$" + v.toFixed(7),
          },
        ]}
      />
      <Button onClick={() => toggle(!expanded)}>
        {expanded ? "收起错题" : "查看路由错题"}
      </Button>
      {expanded &&
        wrong.map((x) => (
          <details key={x.question}>
            <summary>
              <Tag>{x.category}</Tag>
              {x.question}
            </summary>
            <p>期望　{JSON.stringify(x.expected)}</p>
            {variants.map((k) => (
              <div key={k}>
                <b>
                  {names[k]} · {x[k].model} · {x[k].pass ? "通过" : "未通过"}
                </b>
                <pre>{x[k].answer}</pre>
              </div>
            ))}
          </details>
        ))}
    </section>
  );
}
