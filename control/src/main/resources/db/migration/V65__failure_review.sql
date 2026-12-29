create table failure_case (
    id uuid primary key default gen_random_uuid(),
    project integer not null,
    task_id uuid not null,
    topic varchar(128) not null,
    proposal varchar(32) not null,
    cause varchar(32),
    owner_ref varchar(128),
    fix_ref varchar(128),
    severity integer not null check(severity between 1 and 4),
    state varchar(16) not null check(state in ('OPEN','TRIAGED','ASSIGNED','FIXED','VERIFIED','REOPENED')),
    revision bigint not null default 1,
    recurrences integer not null default 0,
    opened_at timestamptz not null default clock_timestamp(),
    unique(project,task_id,topic,proposal),
    foreign key(project,task_id) references task_identity(project,id)
);
comment on table failure_case is '按任务、主题和候选原因合并的整改队列';
comment on column failure_case.id is '整改编号';
comment on column failure_case.project is '所属项目';
comment on column failure_case.task_id is '不可变任务归属';
comment on column failure_case.topic is '受限主题引用';
comment on column failure_case.proposal is '首次观测的候选归因';
comment on column failure_case.cause is '人工确认主因';
comment on column failure_case.owner_ref is '整改责任主体';
comment on column failure_case.fix_ref is '当前修复版本';
comment on column failure_case.severity is '历史最高严重度';
comment on column failure_case.state is '当前审核状态';
comment on column failure_case.revision is '信号及审核累计版本';
comment on column failure_case.recurrences is '验收后复发次数';
comment on column failure_case.opened_at is '最近开始整改的时间';
create index failure_queue on failure_case(project,state,id);
create table failure_event (
    project integer not null references project(id),
    app varchar(128) not null,
    actor varchar(128) not null,
    command_key uuid not null,
    source varchar(32),
    event_id uuid,
    case_id uuid not null references failure_case(id),
    revision bigint not null,
    payload jsonb not null,
    recorded_at timestamptz not null default clock_timestamp(),
    primary key(project,actor,command_key),
    unique(project,app,source,event_id),
    unique(case_id,revision)
);
comment on table failure_event is '整改信号和人工决定的不可变回执';
comment on column failure_event.project is '项目号';
comment on column failure_event.app is '应用范围';
comment on column failure_event.actor is '登录主体';
comment on column failure_event.command_key is '请求幂等键';
comment on column failure_event.source is '信号来源，人工决定为空';
comment on column failure_event.event_id is '来源事件号';
comment on column failure_event.case_id is '整改编号';
comment on column failure_event.revision is '提交后的整改版本';
comment on column failure_event.payload is '结构化观测或审批证据引用';
comment on column failure_event.recorded_at is '服务端受理时间';
