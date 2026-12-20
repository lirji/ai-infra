import {useState} from "react";
import {Alert, Button, Checkbox, Form, Input, InputNumber, Popconfirm, Select, Spin, Tag} from "antd";
import {useQuery} from "@tanstack/react-query";
import axios from "axios";
import type {Scope} from "./Tenancy";
import type {Member} from "./MemberDirectory";

export const field = (name: string, label: string, max = 60) => (
  <Form.Item
    name={name}
    label={label}
    rules={[{ required: true, whitespace: true }]}
  >
    <Input maxLength={max} />
  </Form.Item>
);

export const roles: Record<string, string> = {
  PLATFORM: "平台管理员",
  OWNER: "租户负责人",
  OPERATOR: "项目运营",
  FINANCE: "财务只读",
  VIEWER: "运行只读",
  MAINTAINER: "项目维护",
};
export type Custom = { code: string; title: string; actions: string; hours: number };
export const grants = {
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
export function Rules({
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

export function PermissionPreview({members,url,auth}:{members:Member[];url:string;auth:string}) {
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
