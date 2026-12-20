import {useState} from "react";
import {Link} from "react-router-dom";
import {Alert,Button,Input,Popconfirm,Select,Space} from "antd";
import {grid,type Row,type Save} from "./StudioTable";

export default function Documents({
  rows,
  save,
  busy,
  dataset,
}: {
  rows: Row[];
  save: Save;
  busy: boolean;
  dataset: boolean;
}) {
  const [name, title] = useState(""),
    [body, edit] = useState(""),
    [vars, fill] = useState<Row>({}),
    [answers, answer] = useState(""),
    [split, choose] = useState("DEV");
  const latest = rows.find((x) => x.name === name);
  const variables = [
    ...new Set([...body.matchAll(/\{\{([a-zA-Z0-9_]+)\}\}/g)].map((m) => m[1])),
  ];
  const rendered = body.replace(
    /\{\{([a-zA-Z0-9_]+)\}\}/g,
    (m, k) => vars[k] || m,
  );
  let cases: Row[] = [],
    scores: Row[] = [],
    error = "";
  if (dataset && body) {
    try {
      const list = JSON.parse(body);
      if (
        !Array.isArray(list) ||
        !list.length ||
        list.some(
          (r) =>
            !r ||
            typeof r.question !== "string" ||
            !["DEV", "HOLDOUT"].includes(r.split) ||
            r.expected == null,
        )
      )
        throw Error();
      cases = list.filter((r) => r.split === split);
      if (answers) {
        const values = JSON.parse(answers);
        if (!Array.isArray(values) || values.length !== cases.length)
          throw Error();
        scores = cases.map((r, i) => ({
          ...r,
          question: r.question,
          expected: JSON.stringify(r.expected),
          actual: JSON.stringify(values[i]),
          result:
            JSON.stringify(r.expected) === JSON.stringify(values[i])
              ? "命中"
              : "不符",
        }));
      }
    } catch {
      error = "核对样本数组和答案数组。候选答案数量须等于当前分组题数。";
    }
  }
  return (
    <>
      <section>
        <h2>{dataset ? "数据集编辑" : "模板编辑与预览"}</h2>
        <p>
          {dataset
            ? "每项填写 question、expected 和 split。分组使用 DEV 或 HOLDOUT，同一版本禁止重复题面。"
            : "变量格式为 {{topic}}。只保存模板，变量值留在浏览器。发布前请检查渲染结果。"}
        </p>
        <Input
          aria-label="版本名称"
          placeholder="名称，支持中英文、数字、下划线和短横线"
          maxLength={48}
          value={name}
          onChange={(e) => title(e.target.value)}
        />
        <Input.TextArea
          aria-label="版本正文"
          rows={6}
          value={body}
          maxLength={dataset ? 64000 : 1200}
          onChange={(e) => {
            edit(e.target.value);
            answer("");
          }}
          placeholder={
            dataset
              ? '[{"question":"问题","expected":"参考答案","split":"DEV"}]'
              : "给 {{audience}} 介绍 {{topic}}"
          }
        />
        <Space wrap>
          <Button
            type="primary"
            loading={busy}
            disabled={!body.trim() || !name.trim() || !!error}
            onClick={() =>
              save("/governance/documents", {
                kind: dataset ? "DATASET" : "PROMPT",
                version: latest?.version || 0,
                name,
                body,
              })
            }
          >
            保存新版本
          </Button>
          <span>下一版本 v{(latest?.version || 0) + 1}</span>
        </Space>
        {error && <Alert type="warning" message={error} />}
        {!dataset && body && (
          <>
            <div className="split">
              {variables.map((k) => (
                <Input
                  key={k}
                  aria-label={k}
                  placeholder={k}
                  value={vars[k] || ""}
                  onChange={(e) => fill({ ...vars, [k]: e.target.value })}
                />
              ))}
            </div>
            <h3>渲染结果</h3>
            <pre>{rendered}</pre>
            <Space wrap>
              <Button
                disabled={variables.some((k) => !vars[k])}
                onClick={() => navigator.clipboard.writeText(rendered)}
              >
                复制结果
              </Button>
              <Link to="/prompts">版本对比与灰度发布</Link>
              <Link to="/chat">在线调试</Link>
            </Space>
          </>
        )}
        {dataset && (
          <>
            <h3>离线逐题核对</h3>
            <p>
              候选答案按当前分组原始顺序输入。此处按 JSON
              序列化结果严格比较，结果不参与发布门禁。
            </p>
            <Select
              aria-label="评测分组"
              options={[
                { value: "DEV", label: "开发集" },
                { value: "HOLDOUT", label: "留出集" },
              ]}
              value={split}
              onChange={(v) => {
                choose(v);
                answer("");
              }}
            />
            <Input.TextArea
              value={answers}
              placeholder="候选答案 JSON 数组"
              onChange={(e) => answer(e.target.value)}
            />
            <p>
              {cases.length} 题{" "}
              {scores.length > 0 &&
                "· 命中 " +
                  scores.filter((x) => x.result === "命中").length +
                  " 题"}
            </p>
            {scores.length > 0 &&
              grid(scores, "question expected actual result")}
          </>
        )}
      </section>
      <section>
        <h2>历史版本</h2>
        <p>载入将替换当前草稿，保存时追加新版本。</p>
        {grid(rows, "name version actor created", (r) => (
          <Popconfirm
            title="载入该版本并替换当前草稿？"
            onConfirm={() => {
              title(r.name);
              edit(r.body);
              fill({});
              answer("");
            }}
          >
            <Button size="small">载入</Button>
          </Popconfirm>
        ))}
      </section>
    </>
  );
}
