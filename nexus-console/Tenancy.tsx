import { useState } from "react";
import {
  App,
  Alert,
  Button,
  Drawer,
  Form,
  Input,
  InputNumber,
  Popconfirm,
  Select,
  Space,
  Tag,
  Typography,
} from "antd";
import axios from "axios";
import { useQuery } from "@tanstack/react-query";

export type Scope = {
  id: number;
  tenant: string;
  title: string;
  name: string;
  enabled: boolean;
  permissions: string[];
  role: string;
  version: number;
};
export type Identity = { login: string; platform: boolean; projects: Scope[] };
type Detail = {
  scope: Scope;
  members: {
    login: string;
    role: string;
    project_id?: number;
    expires?: string;
  }[];
  events: { actor: string; action: string; subject: string; created: string }[];
};
const roles: Record<string, string> = {
  PLATFORM: "平台管理员",
  OWNER: "租户负责人",
  OPERATOR: "项目运营",
  FINANCE: "财务只读",
  VIEWER: "运行只读",
  MAINTAINER: "项目维护",
};
const budget = (
  <Form.Item
    name="budget"
    label="每日推理预算（美元）"
    rules={[{ required: true }]}
  >
    <InputNumber min={0.0000001} max={99999} precision={7} />
  </Form.Item>
);
const field = (name: string, label: string, max = 60) => (
  <Form.Item
    name={name}
    label={label}
    rules={[{ required: true, whitespace: true }]}
  >
    <Input maxLength={max} />
  </Form.Item>
);

export function TenantPanel({
  identity,
  scope,
  auth,
  refresh,
}: {
  identity: Identity;
  scope: Scope;
  auth: string;
  refresh: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [code, select] = useState(scope.tenant);
  const [password, show] = useState("");
  const [busy, lock] = useState(false);
  const [form] = Form.useForm();
  const role = Form.useWatch("role", form);
  const action = Form.useWatch("action", form);
  const { message } = App.useApp();
  const headers = { Authorization: auth, "X-Nexus": "console" };
  const base = "/admin/v1/tenancy";
  const root = identity.platform;
  const projects = identity.projects.filter((x) => x.tenant === code);
  const options = Array.from(
    new Map(
      identity.projects
        .filter((x) => root || x.permissions.includes("MEMBERS"))
        .map((x) => [
          x.tenant,
          {
            value: x.tenant,
            label: x.title + " · " + x.tenant + (x.enabled ? "" : "（已停用）"),
          },
        ]),
    ).values(),
  );
  const q = useQuery({
    queryKey: ["tenant", identity.login, code],
    enabled: open,
    retry: false,
    queryFn: async ({ signal }) =>
      (await axios.get<Detail>(base + "/" + code, { headers, signal })).data,
  });
  const detail = q.data;
  async function save(values: Record<string, unknown>, create = false) {
    lock(true);
    show("");
    try {
      const { data } = await axios.post(
        create ? base : base + "/" + code,
        create ? values : { ...values, version: detail?.scope.version },
        { headers, timeout: 12000 },
      );
      if (data.password) show(data.password);
      message.success(
        data.revoked ? "已保存，撤销密钥 " + data.revoked + " 把" : "已保存",
      );
      form.resetFields();
      await refresh();
      if (create) select(String(values.code));
      else await q.refetch();
    } catch (e) {
      const status = axios.isAxiosError(e) && e.response?.status;
      message.error(
        status === 409
          ? "版本冲突、账号或项目无效，或授权未变化。请核对后重试"
          : status === 403
            ? "当前授权不允许此操作"
            : status === 400
              ? "请检查标识、角色、预算与有效期"
              : "提交结果未知，请核对审计记录",
      );
      await q.refetch();
    } finally {
      lock(false);
    }
  }
  return (
    <>
      <Tag>{roles[scope.role]}</Tag>
      {scope.permissions.includes("MEMBERS") && (
        <>
          <Button
            onClick={() => {
              select(scope.tenant);
              setOpen(true);
            }}
          >
            租户与权限
          </Button>
          <Drawer
            title="租户与权限"
            width="min(550px,100vw)"
            open={open}
            destroyOnClose
            closable={!busy}
            maskClosable={!busy}
            keyboard={!busy}
            onClose={() => {
              setOpen(false);
              show("");
            }}
          >
            <Select
              aria-label="管理租户"
              style={{ width: "100%" }}
              value={code}
              options={options}
              disabled={busy}
              onChange={(v) => {
                select(v);
                show("");
                form.resetFields();
              }}
            />
            {q.isError ? (
              <Alert type="error" message="无法读取租户授权" />
            ) : (
              detail && (
                <div key={code}>
                  <h3>项目与访问状态 · 版本 {detail.scope.version}</h3>
                  {projects.map((p) => (
                    <Tag key={p.id}>
                      #{p.id} {p.name}
                    </Tag>
                  ))}
                  {root && !["alpha", "beta"].includes(code) && (
                    <Popconfirm
                      title={
                        detail.scope.enabled
                          ? "停用并永久撤销该租户全部密钥？"
                          : "重新启用租户？旧密钥不会恢复。"
                      }
                      onConfirm={() =>
                        save({
                          action: detail.scope.enabled ? "SUSPEND" : "ENABLE",
                        })
                      }
                    >
                      <Button danger={detail.scope.enabled} disabled={busy}>
                        {detail.scope.enabled ? "停用租户" : "启用租户"}
                      </Button>
                    </Popconfirm>
                  )}
                  {root && detail.scope.enabled && (
                    <details>
                      <summary>新增项目</summary>
                      <Form
                        name="additional"
                        layout="vertical"
                        disabled={busy}
                        onFinish={(v) => save({ ...v, action: "PROJECT" })}
                      >
                        {field("name", "项目名称")}
                        {budget}
                        <Button htmlType="submit">开通项目</Button>
                      </Form>
                    </details>
                  )}
                  <h3>成员 · {detail.members.length}</h3>
                  {detail.members.map((m) => (
                    <div key={m.login}>
                      <Space wrap>
                        <b>{m.login}</b>
                        {roles[m.role]} ·{" "}
                        {m.project_id ? "项目 #" + m.project_id : "全部项目"} ·{" "}
                        {m.expires
                          ? new Date(m.expires).toLocaleString()
                          : "长期"}
                        {detail.scope.enabled &&
                          m.login !== identity.login &&
                          !["team", "viewer", "finance"].includes(m.login) &&
                          (root || m.role !== "OWNER") && (
                            <Popconfirm
                              title="移除成员并撤销其在本租户签发的密钥？"
                              onConfirm={() =>
                                save({ action: "REMOVE", login: m.login })
                              }
                            >
                              <Button size="small" danger disabled={busy}>
                                移除
                              </Button>
                            </Popconfirm>
                          )}
                      </Space>
                    </div>
                  ))}
                  {detail.scope.enabled && (
                    <>
                      <p>
                        运营可调试与管理自己的密钥。负责人另可发布、查看账单和管理普通成员。更改授权将撤销该成员在本租户签发的密钥。
                      </p>
                      <Form
                        name="membership"
                        form={form}
                        layout="vertical"
                        disabled={busy}
                        initialValues={{ role: "VIEWER", action: "CREATE" }}
                        onFinish={(v) =>
                          save({
                            ...v,
                            expires: v.expires
                              ? new Date(v.expires).toISOString()
                              : null,
                          })
                        }
                      >
                        <Form.Item name="action" label="授权方式">
                          <Select
                            options={[
                              { value: "CREATE", label: "新建账号" },
                              { value: "ASSIGN", label: "授权或变更已有账号" },
                            ]}
                          />
                        </Form.Item>
                        {field("login", "账号（小写字母开头，3 至 40 位）", 40)}
                        <Form.Item name="role" label="角色">
                          <Select
                            options={[
                              "VIEWER",
                              "FINANCE",
                              "OPERATOR",
                              ...(root ? ["OWNER"] : []),
                            ].map((value) => ({ value, label: roles[value] }))}
                          />
                        </Form.Item>
                        {role !== "OWNER" && (
                          <>
                            <Form.Item
                              name="project"
                              preserve={false}
                              label="项目范围"
                            >
                              <Select
                                allowClear
                                placeholder="全部项目（含未来新增）"
                                options={projects.map((p) => ({
                                  value: p.id,
                                  label: p.name,
                                }))}
                              />
                            </Form.Item>
                            <Form.Item
                              name="expires"
                              preserve={false}
                              label="到期时间（本地时间，留空长期有效）"
                            >
                              <Input type="datetime-local" />
                            </Form.Item>
                          </>
                        )}
                        <Button type="primary" htmlType="submit">
                          {action === "CREATE" ? "创建成员" : "保存授权"}
                        </Button>
                      </Form>
                      {password && (
                        <Alert
                          type="warning"
                          message="密码仅显示本次，请安全保存"
                          description={
                            <Typography.Text copyable code>
                              {password}
                            </Typography.Text>
                          }
                        />
                      )}
                    </>
                  )}
                  <h3>最近授权记录</h3>
                  {detail.events.map((e, i) => (
                    <p key={i}>
                      {new Date(e.created).toLocaleString()} · {e.actor} ·{" "}
                      {e.action} · {e.subject}
                    </p>
                  ))}
                </div>
              )
            )}
            {root && (
              <details>
                <summary>创建租户</summary>
                <Form
                  name="provision"
                  layout="vertical"
                  disabled={busy}
                  onFinish={(v) => save(v, true)}
                >
                  {field(
                    "code",
                    "租户标识（小写字母开头，可含数字和短横线）",
                    32,
                  )}
                  {field("title", "租户名称")}
                  {field("project", "首个项目")}
                  {budget}
                  <Button htmlType="submit">开通租户</Button>
                </Form>
              </details>
            )}
          </Drawer>
        </>
      )}
    </>
  );
}
