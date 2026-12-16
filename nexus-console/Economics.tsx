import { useState } from "react";
import { Alert, InputNumber, Statistic } from "antd";
type Day = {
  day: string;
  calls: number;
  succeeded: number;
  usd?: number;
  unresolved: number;
};
const dayKey = (d: Date) => d.toISOString().slice(0, 10);
export function forecast(rows: Omit<Day,"succeeded">[], now = new Date()) {
  const closed = rows.filter((r) => r.day < dayKey(now));
  const days = Array.from({ length: 7 }, (_, i) =>
    dayKey(new Date(now.getTime() - (i + 1) * 86400000)),
  );
  const prior = days.map((day) => closed.find((r) => r.day === day));
  if (prior.some((r) => !r || r.unresolved || r.usd == null)) return null;
  const values = prior.map((r) => Number(r!.usd));
  const mean = values.reduce((s, x) => s + x, 0) / 7;
  return {
    mean,
    next: mean * 7,
    spike: values[0] > (2 * values.slice(1).reduce((a, b) => a + b, 0)) / 6,
  };
}
export function Economics({ path, rows }: { path: string; rows: Day[] }) {
  const [goal, setGoal] = useState(99.9);
  const [inputs, set] = useState<(number | null)[]>([null, null, null, null]);
  if (path === "/tco") {
    const [hour, hours, tokens, price] = inputs;
    const valid =
      hour != null &&
      hours != null &&
      tokens != null &&
      tokens > 0 &&
      price != null;
    return (
      <section>
        <h2>自建与托管月成本</h2>
        <p>
          填入同一工作负载的有效报价。自建小时费应包含整组
          GPU、主机、运维与闲置分摊。托管单价应按输入、缓存和输出占比折算。
        </p>
        <div className="parameters">
          {[
            "自建每小时 USD",
            "每月计费小时",
            "每月百万 Token 数",
            "托管 USD / 百万 Token",
          ].map((name, i) => (
            <label key={name}>
              {name}
              <InputNumber
                aria-label={name}
                min={0}
                max={i === 1 ? 744 : 1e9}
                value={inputs[i]}
                onChange={(x) => set(inputs.map((v, k) => (k === i ? x : v)))}
              />
            </label>
          ))}
        </div>
        {valid ? (
          <div className="split">
            <Statistic title="自建 USD" value={hour * hours} precision={2} />
            <Statistic title="托管 USD" value={tokens * price} precision={2} />
            <Statistic
              title="托管减自建 USD"
              value={tokens * price - hour * hours}
              precision={2}
            />
          </div>
        ) : (
          <p>请填全报价，月用量需大于零。</p>
        )}
      </section>
    );
  }
  if (path === "/forecast") {
    const v = forecast(rows);
    return (
      <>
        <h2>未来七日费用</h2>
        <p>
          按最近七个完整 UTC
          日的已估费用均值外推。任何一天缺记录或有待核项时暂停预测。昨日超过此前六日均值两倍时提示异常。
        </p>
        {v ? (
          <>
            <div className="split">
              <Statistic title="日均 USD" value={v.mean} precision={8} />
              <Statistic title="七日预估 USD" value={v.next} precision={8} />
            </div>
            {v.spike && (
              <Alert type="warning" message="昨日费用超过此前六日均值的两倍" />
            )}
          </>
        ) : (
          <Alert type="info" message="缺少连续七日完整计价数据，暂不预测" />
        )}
      </>
    );
  }
  const total = rows.reduce((n, r) => n + r.calls, 0),
    errors = rows.reduce((n, r) => n + r.calls - r.succeeded, 0);
  return (
    <>
      <h2>请求成功率与错误预算</h2>
      <p>
        按近 31 个 UTC
        自然日已入账的请求计算，取消和未知状态均计入未成功。仅试算，不修改线上目标。
      </p>
      <label>
        目标成功率 %{" "}
        <InputNumber
          aria-label="目标成功率"
          min={0}
          max={100}
          precision={3}
          value={goal}
          onChange={(v) => v != null && setGoal(v)}
        />
      </label>
      {total > 0 ? (
        <div className="split">
          <Statistic title="已入账" value={total} />
          <Statistic
            title="成功率"
            value={(100 * (total - errors)) / total}
            precision={3}
            suffix="%"
          />
          <Statistic title="未成功" value={errors} />
          <Statistic
            title="剩余可失败次数（负值为超额）"
            value={
              Math.floor((total * Math.round((100 - goal) * 1000)) / 100000) -
              errors
            }
          />
        </div>
      ) : (
        <p>暂无用量，无法计算。</p>
      )}
    </>
  );
}
