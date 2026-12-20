import {useState} from "react";
import {Link} from "react-router-dom";
import {Button,Form,InputNumber,Popconfirm,Select,Switch,Tag} from "antd";
import {grid,type Row,type Save} from "./StudioTable";

const labels: Row = {
  PII: "敏感信息",
  INJECTION: "注入特征",
  OUTPUT: "输出检查",
  OUTBOUND: "外发限制",
  MODEL: "模型限制",
  LIMIT: "配额",
  DUPLICATE: "幂等重复",
  OBSERVE: "观察",
  MASK: "脱敏",
  BLOCK: "拒绝",
};
export default function Guard({
  data,
  project,
  save,
  busy,
  path,
}: {
  data: Row;
  project: Row;
  save: Save;
  busy: boolean;
  path: string;
}) {
  const [form] = Form.useForm();
  const old = data.guard;
  const options = [...new Set<string>(project.models.map((x: Row) => x.model))];
  const [kind, setKind] = useState<string>();
  const rows = data.events.filter((x: Row) => !kind || kind === x.kind);
  const events = (
    <section>
      <div className="line">
        <h2>最近 100 条安全事件</h2>
        <Select
          aria-label="按规则筛选"
          placeholder="全部规则"
          allowClear
          value={kind}
          onChange={setKind}
          options={Object.keys(labels)
            .slice(0, 7)
            .map((value) => ({ value, label: labels[value] }))}
        />
      </div>
      <p>只记录规则、动作和请求编号。准入前拦截的请求没有用量记录。</p>
      {grid(
        rows.map((x: Row) => ({
          ...x,
          kind: labels[x.kind],
          action: labels[x.action],
        })),
        "created kind action request_id",
        (x) => (
          <Link to={"/usage?trace=" + x.request_id}>定位</Link>
        ),
      )}
    </section>
  );
  if (path === "/risks") return events;
  const security = path === "/security";
  return (
    <>
      {!security && (
        <section>
          <h2>渠道与虚拟模型</h2>
          <p>
            nexus-chat 当前绑定 {project.history[0].provider} /{" "}
            {project.history[0].model}。当前运行配置为 {project.enabled}。
            <Link to="/models">管理发布</Link>
          </p>
          {grid(project.models, "provider model created")}
          <p>
            DeepSeek、Gemini、Anthropic
            兼容渠道仅开放隔离手动联调。每个渠道可在服务环境配置三个凭据槽。控制台不接收密钥。
          </p>
        </section>
      )}
      <section>
        <div className="line">
          <h2>{security ? "输入与输出保护" : "共享限流与选路"}</h2>
          <Tag>策略 v{old.version || 0}</Tag>
        </div>
        <Form
          form={form}
          layout="vertical"
          initialValues={{
            version: 0,
            mode: "OBSERVE",
            injection: false,
            inspect: false,
            outbound: true,
            keyRpm: 0,
            modelRpm: 0,
            preference: "BALANCED",
            ...old,
            allow: old.allow?.split(",").filter(Boolean) || [],
          }}
          onFinish={() => {
            const {
              version,
              mode,
              outbound,
              injection,
              inspect,
              keyRpm,
              modelRpm,
              preference,
              allow,
            } = form.getFieldsValue(true);
            void save("/governance/guard", {
              version,
              mode,
              outbound,
              injection,
              inspect,
              keyRpm,
              modelRpm,
              preference,
              allow: allow.join(","),
            });
          }}
        >
          {security ? (
            <>
              <p>
                规则覆盖常见手机号、邮箱、连续证件或卡号、部分令牌格式。使用前请评估误判。输出检查会拒绝流式请求并跳过缓存。
              </p>
              <Form.Item label="敏感信息" name="mode">
                <Select
                  options={["OBSERVE", "MASK", "BLOCK"].map((value) => ({
                    value,
                    label: labels[value],
                  }))}
                />
              </Form.Item>
              <div className="split">
                {Object.entries({
                  outbound: "允许云端外发",
                  injection: "拦截已知注入特征",
                  inspect: "启用非流式输出检查",
                }).map(([key, title]) => (
                  <Form.Item
                    key={key}
                    name={key}
                    label={title}
                    valuePropName="checked"
                  >
                    <Switch />
                  </Form.Item>
                ))}
              </div>
              <Form.Item
                name="allow"
                label="允许的模型 ID（留空沿用已发布范围）"
              >
                <Select
                  mode="multiple"
                  options={options.map((value) => ({ value }))}
                />
              </Form.Item>
            </>
          ) : (
            <>
              <p>
                两个网关共享项目内的自然分钟计数。0
                表示该维度不限，原有项目预算和并发限制仍生效。
              </p>
              <div className="split">
                {["keyRpm", "modelRpm"].map((k, i) => (
                  <Form.Item
                    key={k}
                    name={k}
                    label={i ? "每模型 RPM" : "每密钥 RPM"}
                    rules={[{ required: true }]}
                  >
                    <InputNumber min={0} max={100000} precision={0} />
                  </Form.Item>
                ))}
              </div>
              <Form.Item name="preference" label="自动路由偏好">
                <Select
                  options={Object.entries({
                    BALANCED: "均衡",
                    QUALITY: "优先质量",
                    COST: "优先费用",
                    LATENCY: "优先延迟",
                  }).map(([value, label]) => ({ value, label }))}
                />
              </Form.Item>
              <p>
                仅影响已批准的候选桶。质量门槛、观察模式和灰度比例继续生效。
              </p>
            </>
          )}
          <Popconfirm
            title="更新本项目策略？同步后将影响新请求。"
            onConfirm={() => form.submit()}
          >
            <Button type="primary" loading={busy}>
              保存网关策略
            </Button>
          </Popconfirm>
        </Form>
      </section>
      {security && events}
    </>
  );
}
