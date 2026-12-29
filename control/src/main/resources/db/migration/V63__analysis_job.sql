create table analysis_job(
    id uuid primary key default gen_random_uuid(),
    project integer not null,
    tenant_ref varchar(128) not null,
    app varchar(128) not null,
    actor varchar(128) not null,
    idem uuid not null,
    task_id uuid not null,
    target_revision bigint not null,
    grant_revision bigint not null,
    grant_created timestamptz not null,
    state text not null check(state in ('QUEUED','RUNNING','COMPLETED','CANCELED')),
    revision bigint not null default 1,
    epoch bigint not null default 0,
    lease_until timestamptz,
    deadline timestamptz not null default now()+interval '1 hour',
    result jsonb,
    cancel_key uuid,
    cancel_expected bigint,
    unique(project,actor,idem),
    unique(project,actor,cancel_key),
    foreign key(project,task_id) references task_identity(project,id),
    check((state='RUNNING')=(lease_until is not null)),
    check((state='COMPLETED')=(result is not null))
);
create index analysis_queue on analysis_job(project,state,deadline);
create unique index analysis_slot on analysis_job(project) where state='RUNNING';
comment on table analysis_job is '按当前委托人权限核验指定工单投影的只读作业与命令回执';
comment on column analysis_job.id is '核查作业号';
comment on column analysis_job.project is '所属项目';
comment on column analysis_job.tenant_ref is '受理时的租户';
comment on column analysis_job.app is '限定应用';
comment on column analysis_job.actor is '提交与执行主体';
comment on column analysis_job.idem is '受理幂等键';
comment on column analysis_job.task_id is '原工单标识';
comment on column analysis_job.target_revision is '固定的步骤投影修订';
comment on column analysis_job.grant_revision is '原始附加授权版本';
comment on column analysis_job.grant_created is '原始授权创建时刻，避免删除重建后重新可见';
comment on column analysis_job.state is '作业状态';
comment on column analysis_job.revision is '每次状态变化递增的修订';
comment on column analysis_job.epoch is '执行领取代际';
comment on column analysis_job.lease_until is '数据库时间定义的执行期限';
comment on column analysis_job.deadline is '最晚允许执行时间';
comment on column analysis_job.result is '核查统计，不含原件、金额和工具参数';
comment on column analysis_job.cancel_key is '取消操作的幂等键';
comment on column analysis_job.cancel_expected is '取消前请求绑定的修订';
