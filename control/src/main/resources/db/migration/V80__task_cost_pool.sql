-- 每个池号在应用内唯一，固定一个账期。后续修订必须引用相同账期及类别的上版原件。
create table task_cost_pool (
    project integer not null references project(id),
    tenant_ref varchar(128) not null,
    app varchar(128) not null,
    pool_ref varchar(128) not null,
    revision bigint not null check(revision>0),
    previous_revision bigint generated always as (nullif(revision-1,0)) stored,
    previous_digest text,
    category text not null check(category in ('INFRA','KNOWLEDGE','SYSTEM')),
    period_start bigint not null check(period_start>=0),
    period_end bigint not null check(period_end>period_start),
    fingerprint text not null check(fingerprint ~ '^[a-f0-9]{64}$'),
    net numeric(38,0) not null check(net>=0),
    excluded numeric(38,0) not null check(excluded>=0),
    unallocated numeric(38,0) not null check(unallocated>=0),
    primary key(project,tenant_ref,app,pool_ref,revision),
    check((previous_digest is null)=(revision=1)),
    check(net>=excluded+unallocated),
    unique(project,tenant_ref,app,pool_ref,revision,category,period_start,period_end,fingerprint),
    foreign key(project,tenant_ref,app,pool_ref,previous_revision,category,period_start,period_end,previous_digest)
        references task_cost_pool(project,tenant_ref,app,pool_ref,revision,category,period_start,period_end,fingerprint)
);
comment on table task_cost_pool is '账期共享费用的独立输入版本，金额均为纳美元';
comment on column task_cost_pool.project is '所属项目';
comment on column task_cost_pool.tenant_ref is '原始租户';
comment on column task_cost_pool.app is '应用';
comment on column task_cost_pool.pool_ref is '跨窗不变的费用池号';
comment on column task_cost_pool.revision is '完整替换版本';
comment on column task_cost_pool.previous_revision is '连续的前一版本';
comment on column task_cost_pool.previous_digest is '前一版本独立摘要';
comment on column task_cost_pool.category is '共享费用类别';
comment on column task_cost_pool.period_start is '计费起点 UTC 秒';
comment on column task_cost_pool.period_end is '计费终点 UTC 秒，不含';
comment on column task_cost_pool.fingerprint is '原账、冲销、汇率、分配依据和全体驱动的规范摘要';
comment on column task_cost_pool.net is '扣除冲销后的总额';
comment on column task_cost_pool.excluded is '经审批的除外金额';
comment on column task_cost_pool.unallocated is '没有驱动量的待分配金额';

create table task_cost_share (
    project integer not null,
    tenant_ref varchar(128) not null,
    app varchar(128) not null,
    pool_ref varchar(128) not null,
    revision bigint not null,
    task_id uuid not null,
    amount numeric(38,0) not null check(amount>=0),
    primary key(project,tenant_ref,app,pool_ref,revision,task_id),
    foreign key(project,tenant_ref,app,pool_ref,revision) references task_cost_pool,
    foreign key(project,task_id) references task_identity(project,id)
);
comment on table task_cost_share is '同池同修订同工单只计一次，不随查询窗口重复累计';
comment on column task_cost_share.project is '所属项目';
comment on column task_cost_share.tenant_ref is '原始租户';
comment on column task_cost_share.app is '应用';
comment on column task_cost_share.pool_ref is '费用池号';
comment on column task_cost_share.revision is '指定池版本';
comment on column task_cost_share.task_id is '稳定工单号';
comment on column task_cost_share.amount is '该工单应承担的纳美元';

create table task_window_pool (
    project integer not null,
    tenant_ref varchar(128) not null,
    app varchar(128) not null,
    version text not null,
    pool_ref varchar(128) not null,
    revision bigint not null,
    primary key(project,version,pool_ref),
    foreign key(project,version) references task_value_snapshot(project,version),
    foreign key(project,tenant_ref,app,pool_ref,revision) references task_cost_pool
);
comment on table task_window_pool is '窗口冻结时使用的费用池版本';
comment on column task_window_pool.project is '所属项目';
comment on column task_window_pool.tenant_ref is '原始租户';
comment on column task_window_pool.app is '应用';
comment on column task_window_pool.version is '窗口版本';
comment on column task_window_pool.pool_ref is '费用池号';
comment on column task_window_pool.revision is '冻结的池版本';

create view task_pool_balance as
select p.project,p.tenant_ref,p.app,p.pool_ref,p.revision,p.net,p.excluded,p.unallocated,
       coalesce(sum(s.amount),0) assigned,p.net-p.excluded-p.unallocated-coalesce(sum(s.amount),0) outstanding
from task_cost_pool p left join task_cost_share s using(project,tenant_ref,app,pool_ref,revision)
group by p.project,p.tenant_ref,p.app,p.pool_ref,p.revision;
comment on view task_pool_balance is '账期池逐版本核销，outstanding 为尚未入窗的已分配金额，禁止多版求和';

-- 无费用池的旧镜像摘要不变。新镜像即使只丢失一条分配也不得通过恢复复核。
create or replace function task_image_digest(p integer, tenant_id text, application text) returns text
language sql stable security invoker set search_path=pg_catalog,public,pg_temp set timezone='UTC' as $$
    with scope as materialized (
        select * from task_identity where project=p and tenant_ref=tenant_id and app=application
    ), facts(kind,body) as (
        select 'identity',to_jsonb(t) from scope t
        union all select 'snapshot',to_jsonb(s) from task_value_snapshot s
            where s.project=p and s.tenant_ref=tenant_id and s.app=application
        union all select 'timeline',to_jsonb(v) from task_timeline v join scope t on v.project=t.project and v.task_id=t.id
        union all select 'step',to_jsonb(v) from step_event v join scope t on v.project=t.project and v.task_id=t.id
        union all select 'request',to_jsonb(v) from task_request_link v join scope t on v.project=t.project and v.task_id=t.id
        union all select 'delivery',to_jsonb(v) from task_delivery_link v join scope t on v.project=t.project and v.task_id=t.id
        union all select 'seal',to_jsonb(v) from task_projection_seal v join scope t on v.project=t.project and v.task_id=t.id
        union all select 'pool',to_jsonb(v) from task_cost_pool v
            where v.project=p and v.tenant_ref=tenant_id and v.app=application
        union all select 'share',to_jsonb(v) from task_cost_share v
            where v.project=p and v.tenant_ref=tenant_id and v.app=application
        union all select 'window_pool',to_jsonb(v) from task_window_pool v
            where v.project=p and v.tenant_ref=tenant_id and v.app=application
    ), rowsums as (
        select sha256(convert_to(kind || body::text,'UTF8')) h from facts
    ), buckets as (
        select get_byte(h,0) bucket,sha256(string_agg(h,''::bytea order by h)) hsum
        from rowsums group by 1
    )
    select encode(sha256(coalesce(string_agg(hsum,''::bytea order by bucket),''::bytea)),'hex') from buckets;
$$;
comment on function task_image_digest(integer,text,text) is '工单事实与投影摘要，含跨窗共享费用池、工单分摊和窗口绑定';
