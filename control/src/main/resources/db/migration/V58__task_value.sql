-- 每次保存独立核验的汇总。原始三源及步骤导出由受限归档保留，不向在线调用追加负载。
create table task_value_snapshot (
    project integer not null references project(id),
    tenant_ref varchar(128) not null,
    app varchar(128) not null,
    start_at bigint not null check(start_at >= 0),
    end_at bigint not null check(end_at > start_at),
    cutoff bigint not null check(cutoff >= end_at),
    revision bigint not null check(revision > 0),
    version text not null check(version ~ '^[a-f0-9]{64}$'),
    window_version text not null check(window_version ~ '^[a-f0-9]{64}$'),
    report jsonb not null check(jsonb_typeof(report)='object' and report->>'decision' in ('HOLD','REVIEW')),
    created_at timestamptz not null default now(),
    primary key(project,tenant_ref,app,start_at,end_at,revision),
    unique(project,version)
);
comment on table task_value_snapshot is '按项目和创建窗口追加的工单费用与价值复核结果，不作为结算依据';
comment on column task_value_snapshot.project is '所属项目';
comment on column task_value_snapshot.tenant_ref is '项目核准租户代号';
comment on column task_value_snapshot.app is '业务应用代号';
comment on column task_value_snapshot.start_at is '创建窗口起始 UTC 秒，含';
comment on column task_value_snapshot.end_at is '创建窗口结束 UTC 秒，不含';
comment on column task_value_snapshot.cutoff is '对账截止 UTC 秒';
comment on column task_value_snapshot.revision is '同一窗口内提交顺序';
comment on column task_value_snapshot.version is '独立价值清单规范摘要';
comment on column task_value_snapshot.window_version is '三源费用窗口版本';
comment on column task_value_snapshot.report is '离线汇总计数、核算分项和缺口';
comment on column task_value_snapshot.created_at is '归档时间';
