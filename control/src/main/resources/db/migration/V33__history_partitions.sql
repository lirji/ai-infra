-- 保留在线原表的主外键和账务唯一性。按月存放冷副本，不参与在线计费。
create table history_cold (
    period date not null check(extract(day from period)=1),
    project int not null,
    kind text not null check(kind in ('DECISION','SPEND')),
    request_id uuid not null,
    detail jsonb not null,
    archived timestamptz not null default transaction_timestamp(),
    primary key(period,project,kind,request_id)
) partition by range(period);
comment on table history_cold is '项目月度决策和生成费用的冷副本，非结算来源';
comment on column history_cold.period is 'UTC 月初日期';
comment on column history_cold.project is '原项目编号';
comment on column history_cold.kind is '决策日志或费用明细';
comment on column history_cold.request_id is '原始请求编号';
comment on column history_cold.detail is '归档时的诊断或账务字段，不包含请求和响应正文';
comment on column history_cold.archived is '副本首次写入时间';
