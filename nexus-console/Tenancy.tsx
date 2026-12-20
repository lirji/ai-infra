import { MemberDirectory, type Member, type Project } from "./MemberDirectory";
import { useState } from "react";
import {
  App,
  Alert,
  Button,
  Drawer,
  Checkbox,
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

type Custom = { code: string; title: string; actions: string; hours: number };
const grants = {
  WORKSPACE: "工作区",
  MONITOR: "监控",
  BILLING: "账单只读",
  KEYS: "密钥全部操作",
  KEY_ISSUE: "签发密钥",
  KEY_ROTATE: "交接本人密钥",
  KEY_REVOKE: "撤销本人密钥",
  RELEASE: "全部发布与恢复操作",
  MODEL_CREATE: "登记模型",
  MODEL_PUBLISH: "发布与回退模型",
};
function Rules({
  items,
  busy,
  save,
}: {
  items: Custom[];
  busy: boolean;
  save: (data: Record<string, unknown>) => Promise<void>;
}) {
  const [form] = Form.useForm();
  const selected: string[] = Form.useWatch("actions", form) || [];
  const hours = Form.useWatch("hours", form);
  const effective = new Set(selected);
  if (selected.some(x=>x.startsWith("KEY")||x.startsWith("MODEL_")||x==="RELEASE"))
    effective.add("WORKSPACE");
  if (effective.has("WORKSPACE")) effective.add("MONITOR");
  const labels = (list: string[]) =>
    list.map((x) => grants[x as keyof typeof grants]).join("、");
  return (
    <details>
      <summary>自定义角色与属性策略 · {items.length}</summary>
      {items.map((r) => (
        <p key={r.code}>
          <b>{r.title}</b> · {r.code} · {labels(r.actions.split(","))} ·{" "}
          {r.hours} 小时
          <Button
            size="small"
            onClick={() =>
              form.setFieldsValue({
                role: r.code,
                name: r.title,
                actions: r.actions.split(","),
                hours: r.hours,
              })
            }
          >
            编辑
          </Button>
          <Popconfirm
            title="删除未分配的角色？"
            onConfirm={() => save({ action: "DELETE_ROLE", role: r.code })}
          >
            <Button danger disabled={busy} size="small">
              删除
            </Button>
          </Popconfirm>
        </p>
      ))}
      <Form
        form={form}
        layout="vertical"
        name="policy"
        initialValues={{ hours: 24, actions: ["MONITOR"] }}
        disabled={busy}
        onFinish={(v) => save({ ...v, action: "ROLE" })}
      >
        <Form.Item
          label="角色代码"
          name="role"
          rules={[
            {
              required: true,
              pattern: /^C_[A-Z][A-Z0-9_]{0,29}$/,
              message: "以 C_ 和大写字母开头，仅限大写字母、数字及下划线",
            },
          ]}
        >
          <Input placeholder="C_ANALYST" />
        </Form.Item>
        {field("name", "角色名称")}
        <Form.Item
          name="actions"
          label="授权动作"
          rules={[{ required: true, type: "array", min: 1 }]}
        >
          <Checkbox.Group
            options={Object.entries(grants).map(([value, label]) => ({
              value,
              label,
            }))}
          />
        </Form.Item>
        <Form.Item
          name="hours"
          label="密钥有效期上限（小时）"
          rules={[{ required: true }]}
        >
          <InputNumber min={1} max={720} precision={0} />
        </Form.Item>
        <Alert
          message={"实际权限 · " + (labels([...effective]) || "无")}
          description={
            (effective.has("KEYS") || effective.has("KEY_ISSUE")
              ? "密钥最长 " + hours + " 小时，且不超过成员授权期限。"
              : "") +
            "仅在成员授权的项目和时段内生效。修改角色会撤销关联成员在本租户的密钥。"
          }
        />
        <Button type="primary" htmlType="submit">
          保存角色
        </Button>
      </Form>
    </details>
  );
}

export function ProjectSelector({select,...props}:React.ComponentProps<typeof TenantPanel>&{select:(id:number)=>void}){
  return <>
    <Select aria-label="切换项目" value={props.scope.id} style={{width:185}} onChange={select}
      options={props.identity.projects.filter(x=>x.enabled).map(x=>({value:x.id,label:x.title+" / "+x.name+" · #"+x.id}))}/>
    <TenantPanel {...props}/>
  </>
}

function PermissionPreview({members,url,auth}:{members:Member[];url:string;auth:string}) {
  const [login,choose]=useState<string>()
  const q=useQuery({
    queryKey:["permission-preview",url,login],enabled:!!login,
    queryFn:async({signal})=>(await axios.get<{projects:Scope[];central:boolean}>(url,{
      params:{login},headers:{Authorization:auth},signal,timeout:6000})).data,
  })
  return <div style={{marginBlock:16}}>
    <Select showSearch allowClear aria-label="权限预览" placeholder="选择成员预览当前权限" style={{width:"100%"}}
      value={login} onChange={choose} options={members.map(m=>({label:m.login,value:m.login}))}/>
    {q.isFetching?<Spin/>:q.isError?<Alert type="warning" message="权限查询失败" action={<Button onClick={()=>q.refetch()}>重试</Button>}/>:q.data&&<>
      {!q.data.projects.length&&<p>当前没有生效的项目授权</p>}
      {q.data.projects.map(p=><p key={p.id}><b>{p.name} · {p.role_title||roles[p.role]||p.role}</b><br/>
        {p.permissions.map(a=><Tag key={a}>{grants[a as keyof typeof grants]|| (a==="MEMBERS"?"成员管理":a)}</Tag>)}</p>)}
      {q.data.central&&<Alert type="info" message="这里列出本租户的有效授权。监控还需本人登录后通过中央授权核验。"/>}
    </>}
  </div>
}
