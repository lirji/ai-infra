create table task_identity (
    id uuid primary key default gen_random_uuid(),
    project integer not null references project(id),
    tenant_ref varchar(128) not null,
    app varchar(128) not null,
    task_ref varchar(128) not null,
    mapping_revision varchar(128) not null,
    opened_at bigint not null check(opened_at>=0),
    unique(tenant_ref,app,task_ref),
    unique(project,id)
);
create index task_list on task_identity(project,app,opened_at desc,id desc);
comment on table task_identity is '从独立工单清单登记的不可变任务归属';
comment on column task_identity.id is '平台任务号';
comment on column task_identity.project is '所属项目';
comment on column task_identity.tenant_ref is '来源租户';
comment on column task_identity.app is '应用';
comment on column task_identity.task_ref is '脱敏业务任务引用';
comment on column task_identity.mapping_revision is '映射修订';
comment on column task_identity.opened_at is '创建时刻 UTC 秒';

create table step_event (
    project integer not null,
    task_id uuid not null,
    source_ref varchar(128) not null,
    event_id varchar(128) not null,
    stream_ref varchar(128) not null,
    sequence_no bigint not null check(sequence_no>0),
    payload_digest text not null check(payload_digest ~ '^[a-f0-9]{64}$'),
    primary key(project,source_ref,event_id),
    unique(project,source_ref,stream_ref,sequence_no),
    foreign key(project,task_id) references task_identity(project,id)
);
comment on table step_event is '脱敏步骤事件唯一性与原件校验索引';
comment on column step_event.project is '项目';
comment on column step_event.task_id is '归属任务';
comment on column step_event.source_ref is '生产者';
comment on column step_event.event_id is '源事件编号';
comment on column step_event.stream_ref is '单写者事件流';
comment on column step_event.sequence_no is '流内序号';
comment on column step_event.payload_digest is '规范化步骤事件摘要';

create table task_timeline (
    project integer not null,
    task_id uuid not null,
    version text not null,
    cutoff bigint not null,
    business_state text not null check(business_state in ('OPEN','TRANSFERRED','SOLVED','UNSOLVED','REOPENED','UNKNOWN')),
    assisted boolean,
    complete boolean not null,
    steps jsonb not null check(jsonb_typeof(steps)='array'),
    revision bigint generated always as identity,
    primary key(project,task_id,version),
    foreign key(project,task_id) references task_identity(project,id),
    foreign key(project,version) references task_value_snapshot(project,version)
);
create index task_history on task_timeline(project,task_id,cutoff desc,revision desc);
comment on table task_timeline is '同一导出版本内的脱敏工单及步骤投影，不保存费用';
comment on column task_timeline.project is '所属项目';
comment on column task_timeline.task_id is '任务标识';
comment on column task_timeline.version is '冻结清单摘要';
comment on column task_timeline.cutoff is '覆盖截止 UTC 秒';
comment on column task_timeline.business_state is '独立工单系统最后状态';
comment on column task_timeline.assisted is '实质人工处理，未知为空';
comment on column task_timeline.complete is '工单与执行证据是否充分';
comment on column task_timeline.steps is '只含受限引用与步骤状态的投影';
comment on column task_timeline.revision is '投影修订序号';
