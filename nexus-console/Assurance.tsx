import { useState } from "react";
import { Button, Input, Modal, Select, Radio, Space, Tag } from "antd";
type Row = Record<string, any>;
const causes: Record<string,string> = {RETRIEVAL:"检索", REASONING:"推理", TOOL:"工具", FORMAT:"格式"};
type Submit = (r: Row) => Promise<boolean>;
export function Ballots({
  rows,
  promote,
  submit,
  busy,
}: {
  rows: Row[];
  promote?: Submit;
  submit: Submit;
  busy: boolean;
}) {
  const [id, choose] = useState("");
  const [source, select] = useState<Row>();
  const [kind, classify] = useState<string>();
  const [expected, edit] = useState("");
  const todo = rows.filter((r) => r.score == null);
  const r = todo.find((x) => x.id === id) || todo[0];
  if (!rows.length) return null;
  return (
    <section>
      <h2>独立人工复核</h2>
      <p>
        已审 {rows.length - todo.length} / {rows.length}　待审中有{" "}
        {todo.filter((x) => x.disputed).length}{" "}
        份存在双模型分歧，优先展示。提交后显示裁判分，终评将纳入审计。
      </p>
      {r && (
        <Ballot
          key={r.id}
          r={r}
          busy={busy}
          submit={submit}
          next={() => {
            choose(todo[(todo.indexOf(r) + 1) % todo.length].id);
          }}
          multiple={todo.length > 1}
        />
      )}
      <details>
        <summary>已完成的终评</summary>
        {rows
          .filter((x) => x.score != null)
          .map((x) => (
            <p key={x.id}>
              {x.question} · 两位裁判 {x.judge_a} / {x.judge_b} · 终评 {x.score}{" "}
              · {x.note}
              {x.attribution ? <Tag>已入库 · {causes[x.attribution]}</Tag> :
                promote && x.score < 2 && <Button disabled={busy} type="link"
                  onClick={() => { select(x); edit(""); classify(undefined); }}>加入回归</Button>}
            </p>
          ))}
      </details>
      <Modal open={!!source} title="纳入公开回归题库" okText="保存到题库"
        okButtonProps={{disabled: !kind || !expected.trim()}} confirmLoading={busy}
        onCancel={() => select(undefined)}
        onOk={async () => {
          if (source && promote && await promote({id: source.id, expected, kind})) select(undefined);
        }}>
        <p>{source?.question}</p>
        <Select style={{width:"100%", marginBottom:12}} value={kind} placeholder="确认失败原因"
          onChange={classify} options={Object.entries(causes).map(([value,label])=>({value,label}))}/>
        <Input.TextArea rows={3} maxLength={256} value={expected}
          onChange={e=>edit(e.target.value)} placeholder="填写严格 JSON 参考答案" />
        <p>仅保存人工核实的公开题。已有题保持原样，保存后不会自动发起推理。</p>
      </Modal>
    </section>
  );
}
function Ballot({
  r,
  busy,
  submit,
  next,
  multiple,
}: {
  r: Row;
  busy: boolean;
  submit: Submit;
  next: () => void;
  multiple: boolean;
}) {
  const [score, grade] = useState<number>();
  const [note, write] = useState("");
  return (
    <>
      <b>{r.question}</b>
      <p>评分依据 · {r.rubric}</p>
      <blockquote
        style={{
          whiteSpace: "pre-wrap",
          marginInline: 0,
          padding: 14,
          background: "#f1f6ff",
        }}
      >
        {r.answer}
      </blockquote>
      <Radio.Group
        value={score}
        onChange={(e) => grade(e.target.value)}
        options={[
          { value: 0, label: "不符合" },
          { value: 1, label: "部分符合" },
          { value: 2, label: "全部符合" },
        ]}
      />
      <Input
        value={note}
        maxLength={300}
        placeholder="填写终评依据"
        onChange={(e) => write(e.target.value)}
        style={{ marginBlock: 12 }}
      />
      <Space wrap>
        <Button
          type="primary"
          disabled={busy || score == null || !note.trim()}
          onClick={() => submit({ kind: "answer", id: r.id, score, note })}
        >
          提交终评
        </Button>
        <Button disabled={!multiple || busy} onClick={next}>
          暂时跳过
        </Button>
      </Space>
    </>
  );
}
export function Charge({
  r,
  busy,
  submit,
}: {
  r: Row;
  busy: boolean;
  submit: Submit;
}) {
  const [visible, open] = useState(false);
  const [note, write] = useState("");
  if (r.proposed == null) return <Tag>等待完整凭据</Tag>;
  return (
    <>
      <Button onClick={() => open(true)}>审批费用</Button>
      <Modal
        title="确认供应商费用"
        open={visible}
        confirmLoading={busy}
        onCancel={() => open(false)}
        okButtonProps={{ disabled: !note.trim() }}
        onOk={async () => {
          if (
            await submit({
              kind: "charge",
              id: r.id,
              digest: r.digest,
              usd: r.proposed,
              note,
            })
          )
            open(false);
        }}
      >
        <p>{r.id}</p>
        <p>
          已结束账期内仅此请求待核。冻结 ${r.pending}，账单剩余差额 $
          {r.proposed}。确认后将以该金额计入对账，不修改原始用量。
        </p>
        <p style={{ overflowWrap: "anywhere" }}>账单 SHA-256 · {r.digest}</p>
        <Input.TextArea
          value={note}
          onChange={(e) => write(e.target.value)}
          maxLength={300}
          placeholder="请核对供应商凭据，填写核对依据"
        />
      </Modal>
    </>
  );
}
export function Advice({ d }: { d: Row }) {
  const f = d.forecast || {};
  const list: string[] = [];
  if (d.pending.length)
    list.push(
      "先核对 " + d.pending.length + " 条待核记录，缺少供应商金额时保留冻结。",
    );
  if (d.anomalies.length)
    list.push(
      "发现 " +
        d.anomalies.length +
        " 条高用量请求，建议定位请求并启用上下文预算。",
    );
  const largest = d.costs.find((r: Row) => r.amount > 0);
  if (largest)
    list.push(
      "近 30 天费用最高的密钥分组为 " +
        (largest.label || "未标记") +
        " · " +
        largest.model +
        "，已估 $" +
        Number(largest.amount).toFixed(6) +
        "。先按题型回放低价模型，通过质量门槛后再灰度。",
    );
  if (d.costs.some((r: Row) => r.department === "未分配" && r.amount > 0))
    list.push("存在未分配部门的已计费密钥，请先补齐费用归属。");
  if (f.trend > 0 && f.tomorrow != null)
    list.push("费用趋势上升，建议按明日预测复核密钥日上限。");
  return (
    <section>
      <h2>用量趋势与优化建议</h2>
      <p>
        过去 28 天 · {f.days || 0} 个有金额的完整 UTC 日 · 明日估算{" "}
        {f.tomorrow == null ? "暂不可用" : "$" + Number(f.tomorrow).toFixed(6)}
      </p>
      <p>
        线性趋势至少需要七个有效日期。存在待核费用时暂停，预测上限为均值三倍。以下建议不会自动修改策略。
      </p>
      <ul>
        {list.map((x) => (
          <li key={x}>{x}</li>
        ))}
      </ul>
    </section>
  );
}
