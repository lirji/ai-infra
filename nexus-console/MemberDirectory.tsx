import { useEffect, useState } from "react";
import {
  Button,
  Input,
  Pagination,
  Select,
  Space,
  Tag,
  Typography,
} from "antd";

export type Member = {
  login: string;
  role: string;
  projects?: string;
  starts?: string;
  expires?: string;
};
export type Project = { id: number; name: string };

function status(m: Member, now: number): keyof typeof colors {
  if (m.expires && Date.parse(m.expires) <= now) return "已到期";
  if (m.starts && Date.parse(m.starts) > now) return "待生效";
  return "生效中";
}

const colors = { 已到期: "default", 待生效: "gold", 生效中: "green" };
const pageSize = 8;

export function MemberDirectory({
  members,
  projects,
  enabled,
  describe,
  actions,
}: {
  members: Member[];
  projects: Project[];
  enabled: boolean;
  describe: (role: string) => { title: string; permissions: string };
  actions: (member: Member) => React.ReactNode;
}) {
  const [query, search] = useState("");
  const [state, filter] = useState("全部时段");
  const [page, turn] = useState(1);
  const [now, tick] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => tick(Date.now()), 15000);
    return () => clearInterval(timer);
  }, []);
  const names = new Map(projects.map((p) => [p.id, p.name]));
  const keyword = query.trim().toLowerCase();
  const matchesProject = projects.some((p) =>
    (p.name + " #" + p.id).toLowerCase().includes(keyword),
  );
  const matches = members.flatMap((m) => {
    const period = status(m, now);
    if (state !== "全部时段" && state !== period) return [];
    const role = describe(m.role);
    const scope = m.projects
      ?.split(",")
      .map((id) => (names.get(Number(id)) ?? "未知项目") + " #" + id);
    const text = [m.login, m.role, role.title, ...(scope ?? [])];
    if (
      (scope || !matchesProject) &&
      !text.some((value) => value.toLowerCase().includes(keyword))
    )
      return [];
    return [{ m, role, period, scope }];
  });
  const current = Math.min(
    page,
    Math.max(1, Math.ceil(matches.length / pageSize)),
  );
  return (
    <section aria-label="成员授权">
      <h3>
        成员 · {matches.length}
        {matches.length !== members.length && " / " + members.length}
      </h3>
      <div style={{ display: "flex", gap: 8 }}>
        <Input
          allowClear
          aria-label="搜索成员"
          placeholder="账号、角色或项目"
          value={query}
          onChange={(e) => {
            search(e.target.value);
            turn(1);
          }}
        />
        <Select
          aria-label="授权时段"
          style={{ minWidth: 116 }}
          value={state}
          options={["全部时段", ...Object.keys(colors)].map((value) => ({
            value,
            label: value,
          }))}
          onChange={(value) => {
            filter(value);
            turn(1);
          }}
        />
      </div>
      {!members.length ? (
        <p>该租户还没有成员</p>
      ) : (
        !matches.length && (
          <p>
            没有符合条件的成员
            <Button
              type="link"
              onClick={() => {
                search("");
                filter("全部时段");
                turn(1);
              }}
            >
              清除筛选
            </Button>
          </p>
        )
      )}
      {matches
        .slice((current - 1) * pageSize, current * pageSize)
        .map(({ m, role, period, scope }) => (
          <div
            key={m.login}
            style={{
              paddingBlock: 14,
              borderBottom: "1px solid rgba(128,128,128,.2)",
              overflowWrap: "anywhere",
            }}
          >
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                gap: 8,
                flexWrap: "wrap",
              }}
            >
              <Space wrap>
                <b>{m.login}</b>
                {role.title}
                <Tag color={enabled ? colors[period] : "default"}>
                  {enabled ? period : "租户停用"}
                </Tag>
              </Space>
              <Space>{actions(m)}</Space>
            </div>
            <div style={{ marginBlock: 5 }}>
              {scope?.join("、") ?? "全部项目（含未来新增）"}
            </div>
            <Typography.Text type="secondary">
              {role.permissions}
            </Typography.Text>
            <div>
              {m.starts && new Date(m.starts).toLocaleString() + " 起 · "}
              {m.expires
                ? new Date(m.expires).toLocaleString() + " 到期"
                : "长期有效"}
            </div>
          </div>
        ))}
      <Pagination
        size="small"
        hideOnSinglePage
        showSizeChanger={false}
        current={current}
        pageSize={pageSize}
        total={matches.length}
        onChange={turn}
      />
    </section>
  );
}
