import { Rules, type Custom, grants, field, roles, PermissionPreview } from "./TenantPermissions";
import { MemberDirectory, type Member, type Project } from "./MemberDirectory";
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
  Spin,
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
  role_title?: string;
  hours?: number;
  role: string;
  version: number;
};
export type Identity = { login: string; platform: boolean; projects: Scope[] };
type Detail = {
  scope: Scope;
  roles: Custom[];
  enterprise: boolean;
  casdoor?: boolean;
  centralMonitor?: boolean;
  members: Member[];
  builtins?: Record<string, string[]>;
  projects?: Project[];
  events: { actor: string; action: string; subject: string; created: string }[];
};
function localTime(value?: string) {
  if (!value) return undefined;
  const date = new Date(value);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 19);
}
const budget = (
  <Form.Item
    name="budget"
    label="每日推理预算（美元）"
    rules={[{ required: true }]}
  >
    <InputNumber min={0.0000001} max={99999} precision={7} />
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
  const projects =
    detail?.projects ?? identity.projects.filter((x) => x.tenant === code);
  function describe(role: string) {
    const custom = detail?.roles.find((r) => r.code === role);
    const actions = custom?.actions.split(",") ?? detail?.builtins?.[role];
    return {
      title: custom?.title ?? roles[role] ?? role,
      permissions:
        actions
          ?.map((x) =>
            x === "MEMBERS"
              ? "管理成员与角色"
              : (grants[x as keyof typeof grants] ?? x),
          )
          .join("、") || "暂无权限明细",
    };
  }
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
      // 仅广播失效信号，其他标签自行向服务端核实当前权限。
      try {
        const channel=new BroadcastChannel("nexus.permissions")
        channel.postMessage("refresh")
        channel.close()
      } catch { /* 不支持跨页通信时仍有周期复核 */ }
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
      <Tag>{scope.role_title || roles[scope.role]}</Tag>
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
            width="min(660px,100vw)"
            open={open}
            destroyOnClose
            closable={!busy}
            maskClosable={!busy}
            keyboard={!busy}
            onClose={() => {
              form.resetFields();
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
            {q.isLoading && <Spin />}
            {q.isError ? (
              <Alert
                type="error"
                message="无法读取租户授权"
                action={<Button onClick={() => q.refetch()}>重试</Button>}
              />
            ) : (
              detail && (
                <div key={code}>
                  {detail.casdoor && <Alert
                    showIcon type="info" style={{marginTop: 16}}
                    message="登录身份由 Casdoor 验证"
                    description={detail.centralMonitor
                      ? "监控权限需要同时满足 auth-platform 的项目范围和此处的成员授权。"
                      : "成员需先在 auth-platform 中启用。项目、角色和有效期在这里管理。"}
                  />}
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
                  {detail.scope.enabled && (
                    <Rules
                      key={detail.scope.version}
                      items={detail.roles}
                      busy={busy}
                      save={save}
                    />
                  )}
                  <PermissionPreview key={code+":"+detail.scope.version} members={detail.members} url={base+"/"+code+"/preview"} auth={auth}/>
                  <MemberDirectory
                    members={detail.members}
                    projects={projects}
                    enabled={detail.scope.enabled}
                    describe={describe}
                    actions={(m) =>
                      detail.scope.enabled &&
                      m.login !== identity.login &&
                      !["team", "viewer", "finance"].includes(m.login) &&
                      (root || m.role !== "OWNER") && (
                        <>
                          <Button
                            size="small"
                            disabled={busy}
                            onClick={() => {
                              show("");
                              form.resetFields();
                              form.setFieldsValue({
                                action: "ASSIGN",
                                login: m.login,
                                role: m.role,
                                range: m.projects ? "select" : "all",
                                projects: m.projects?.split(",").map(Number),
                                starts: localTime(m.starts),
                                expires: localTime(m.expires),
                              });
                              requestAnimationFrame(() =>
                                form.scrollToField("login", {
                                  block: "center",
                                  focus: true,
                                }),
                              );
                            }}
                          >
                            编辑授权
                          </Button>
                          <Popconfirm
                            title={
                              "移除 " +
                              m.login +
                              " 并撤销其在本租户签发的密钥？"
                            }
                            onConfirm={() =>
                              save({ action: "REMOVE", login: m.login })
                            }
                          >
                            <Button size="small" danger disabled={busy}>
                              移除
                            </Button>
                          </Popconfirm>
                        </>
                      )
                    }
                  />
                  {detail.scope.enabled && (
                    <>
                      <h3>
                        {action === "ASSIGN" ? "调整账号授权" : "添加成员"}
                      </h3>
                      <Form
                        name="membership"
                        form={form}
                        layout="vertical"
                        disabled={busy}
                        initialValues={{ role: "VIEWER", action: detail.casdoor ? (root ? "FEDERATE" : "ASSIGN") : "CREATE" }}
                        onFinish={(v) =>
                          save({
                            ...v,
                            projects: v.range === "select" ? v.projects : null,
                            starts: v.starts
                              ? new Date(v.starts).toISOString()
                              : null,
                            expires: v.expires
                              ? new Date(v.expires).toISOString()
                              : null,
                          })
                        }
                      >
                        <Form.Item name="action" label="授权方式">
                          <Select
                            options={[
                              ...(root && detail.enterprise
                                ? [
                                    {
                                      value: "FEDERATE",
                                      label: detail.casdoor ? "绑定 Casdoor 账号" : "绑定企业新账号",
                                    },
                                  ]
                                : []),
                              ...(detail.casdoor ? [] : [{ value: "CREATE", label: "新建账号" }]),
                              { value: "ASSIGN", label: "授权或变更已有账号" },
                            ]}
                          />
                        </Form.Item>
                        <Form.Item
                          name="login"
                          label="账号（小写字母开头，3 至 40 位）"
                          rules={[
                            {
                              required: true,
                              pattern: /^[a-z][a-z0-9_.-]{2,39}$/,
                              message:
                                "请输入 3 至 40 位账号，可含小写字母、数字、点、短横线和下划线",
                            },
                          ]}
                        >
                          <Input maxLength={40} />
                        </Form.Item>
                        {action === "FEDERATE" &&
                          field("subject", detail.casdoor ? "Casdoor 用户 ID（sub）" : "企业用户标识（sub）", 255)}
                        <Form.Item name="role" label="角色">
                          <Select
                            options={[
                              "VIEWER",
                              "FINANCE",
                              "OPERATOR",
                              ...(root ? ["OWNER"] : []),
                              ...detail.roles.map((r) => r.code),
                            ].map((value) => ({
                              value,
                              label:
                                roles[value] ||
                                detail.roles.find((x) => x.code === value)
                                  ?.title,
                            }))}
                          />
                        </Form.Item>
                        {role !== "OWNER" && (
                          <>
                            <h4>属性策略 · 所有条件同时满足</h4>
                            <Form.Item
                              name="range"
                              preserve={false}
                              label="项目范围"
                              initialValue="all"
                            >
                              <Select
                                options={[
                                  {
                                    value: "all",
                                    label: "全部项目（含未来新增）",
                                  },
                                  { value: "select", label: "仅指定项目" },
                                ]}
                              />
                            </Form.Item>
                            <Form.Item noStyle shouldUpdate>
                              {({ getFieldValue }) =>
                                getFieldValue("range") === "select" ? (
                                  <Form.Item
                                    name="projects"
                                    preserve={false}
                                    rules={[
                                      { required: true, type: "array", min: 1 },
                                    ]}
                                    label="允许访问的项目"
                                  >
                                    <Select
                                      mode="multiple"
                                      options={projects.map((p) => ({
                                        value: p.id,
                                        label: p.name + " #" + p.id,
                                      }))}
                                    />
                                  </Form.Item>
                                ) : null
                              }
                            </Form.Item>
                            <Form.Item
                              name="starts"
                              preserve={false}
                              label="生效时间（本地时间，留空立即生效）"
                            >
                              <Input type="datetime-local" step={1} />
                            </Form.Item>
                            <Form.Item
                              name="expires"
                              dependencies={["starts"]}
                              rules={[
                                ({ getFieldValue }) => ({
                                  async validator(_, value) {
                                    if (!value) return;
                                    if (Date.parse(value) <= Date.now())
                                      throw new Error(
                                        "到期时间必须晚于当前时间",
                                      );
                                    if (
                                      Date.parse(value) <=
                                      Date.parse(getFieldValue("starts"))
                                    )
                                      throw new Error(
                                        "到期时间必须晚于生效时间",
                                      );
                                  },
                                }),
                              ]}
                              preserve={false}
                              label="到期时间（本地时间，留空长期有效）"
                            >
                              <Input type="datetime-local" step={1} />
                            </Form.Item>
                          </>
                        )}
                        <Form.Item noStyle shouldUpdate>
                          {({ getFieldsValue }) => {
                            const v = getFieldsValue();
                            const chosen = projects.filter(
                              (x) =>
                                v.role === "OWNER" ||
                                v.range !== "select" ||
                                v.projects?.includes(x.id),
                            );
                            const stop = v.expires
                              ? Date.parse(v.expires)
                              : Infinity;
                            const start = v.starts ? Date.parse(v.starts) : 0;
                            const valid =
                              stop > Math.max(start, Date.now()) &&
                              chosen.length > 0;
                            return (
                              <Alert
                                type={valid ? "info" : "warning"}
                                message={
                                  valid
                                    ? (start > Date.now()
                                        ? "等待生效"
                                        : "立即生效") +
                                      " · " +
                                      chosen.length +
                                      " 个项目"
                                    : "请检查项目与授权时段"
                                }
                                description={
                                  <>
                                    <div>{describe(v.role).permissions}</div>
                                    <div>
                                      {v.role === "OWNER" ||
                                      v.range !== "select"
                                        ? "全部项目（含未来新增）"
                                        : chosen
                                            .map((p) => p.name + " #" + p.id)
                                            .join("、")}
                                    </div>
                                    {v.action === "ASSIGN" &&
                                      detail.members.some(
                                        (m) => m.login === v.login,
                                      ) && (
                                        <Typography.Text type="danger">
                                          变更将撤销 {v.login}{" "}
                                          在本租户签发的密钥。
                                        </Typography.Text>
                                      )}
                                  </>
                                }
                              />
                            );
                          }}
                        </Form.Item>
                        <Button type="primary" htmlType="submit">
                          {action === "CREATE" ? "创建成员" : "保存授权"}
                        </Button>
                        {action === "ASSIGN" && (
                          <Button
                            type="link"
                            onClick={() => form.resetFields()}
                          >
                            取消编辑
                          </Button>
                        )}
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

export function ProjectSelector({select,...props}:React.ComponentProps<typeof TenantPanel>&{select:(id:number)=>void}){
  return <>
    <Select aria-label="切换项目" value={props.scope.id} style={{width:185}} onChange={select}
      options={props.identity.projects.filter(x=>x.enabled).map(x=>({value:x.id,label:x.title+" / "+x.name+" · #"+x.id}))}/>
    <TenantPanel {...props}/>
  </>
}
