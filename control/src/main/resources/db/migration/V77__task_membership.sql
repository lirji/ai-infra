-- 仅受限目录同步方可写。按项目、租户和登录映射保存完整修订历史，未登记主体沿用旧授权流程。
create table task_membership (
    project integer not null references project(id),
    tenant_ref varchar(128) not null check(tenant_ref<>''),
    subject_ref varchar(128) not null check(subject_ref<>''),
    org_revision bigint not null check(org_revision>0),
    person_ref varchar(128) not null check(person_ref<>''),
    member_ref varchar(128) not null check(member_ref<>''),
    department_ref varchar(128) not null check(department_ref<>''),
    active boolean not null,
    valid_until timestamptz not null check(isfinite(valid_until)),
    notification uuid not null unique,
    recorded_at timestamptz not null default clock_timestamp(),
    primary key(project,tenant_ref,subject_ref,org_revision)
);
comment on table task_membership is '受限组织目录完整快照事件，撤销和过期后不得回退至旧授权';
comment on column task_membership.project is '业务项目';
comment on column task_membership.tenant_ref is '当前租户';
comment on column task_membership.subject_ref is '平台登录映射';
comment on column task_membership.org_revision is '当前项目与账号下单调增加的组织修订';
comment on column task_membership.person_ref is '独立目录自然人引用';
comment on column task_membership.member_ref is '租户内成员引用';
comment on column task_membership.department_ref is '部门引用';
comment on column task_membership.active is '当前任职有效';
comment on column task_membership.valid_until is '权威快照有效截止，不含';
comment on column task_membership.notification is '全局唯一目录变更通知';
comment on column task_membership.recorded_at is '本地接收时刻';

alter table feature_grant add column org_revision bigint check(org_revision>0);
alter table feature_grant add constraint feature_grant_org foreign key(project,tenant_ref,subject_ref,org_revision)
    references task_membership(project,tenant_ref,subject_ref,org_revision);
comment on column feature_grant.org_revision is '显式复核后绑定的组织修订，一旦登记组织快照就不再接受空值授权';

create function sync_task_membership(p integer, tenant_id text, login_ref text, revision bigint, person text,
    membership text, department text, enabled boolean, expiration timestamptz, ticket uuid)
returns bigint language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare current_revision bigint; prior task_membership%rowtype;
begin
    perform id from project where id=p and tenant=tenant_id for no key update;
    if not found then raise exception 'MEMBERSHIP_SCOPE'; end if;
    select max(org_revision) into current_revision from task_membership
        where project=p and tenant_ref=tenant_id and subject_ref=login_ref;
    select * into prior from task_membership where notification=ticket;
    if found then
        if (prior.project,prior.tenant_ref,prior.subject_ref,prior.org_revision,prior.person_ref,prior.member_ref,
            prior.department_ref,prior.active,prior.valid_until)
           is distinct from (p,tenant_id,login_ref,revision,person,membership,department,enabled,expiration)
            then raise exception 'MEMBERSHIP_CONFLICT'; end if;
        return current_revision;
    end if;
    if revision<=current_revision then raise exception 'MEMBERSHIP_STALE'; end if;
    insert into task_membership(project,tenant_ref,subject_ref,org_revision,person_ref,member_ref,
        department_ref,active,valid_until,notification)
        values(p,tenant_id,login_ref,revision,person,membership,department,enabled,expiration,ticket);
    -- 保留原授权信息用于审计。新修订不自动继承前一部门或同名旧账号的权限。
    insert into event_outbox(project,topic,reference) values(p,'TASK_MEMBERSHIP_CHANGED',ticket::text);
    return revision;
end;
$$;
revoke execute on function sync_task_membership(integer,text,text,bigint,text,text,text,boolean,timestamptz,uuid) from public;
comment on function sync_task_membership(integer,text,text,bigint,text,text,text,boolean,timestamptz,uuid)
    is '按通知幂等导入组织完整快照，旧通知精确重放只返回当前水位';

-- 再授权不能复用旧页令牌、作业和付费票绑定的授权创建时刻。
create function refresh_task_grant_binding() returns trigger language plpgsql security invoker
set search_path=pg_catalog,public,pg_temp as $$
begin
    if new.org_revision is not null and (tg_op='INSERT' or new.org_revision is distinct from old.org_revision) then
        new.created_at:=clock_timestamp();
    end if;
    return new;
end;
$$;
create trigger task_grant_binding before insert or update of org_revision on feature_grant
    for each row execute function refresh_task_grant_binding();

-- 必须先取最新修订再判断有效性，不能跳过已离职或过期快照而选中更早的任职。
create or replace view task_live_grant as
select g.project,g.tenant_ref,g.subject_ref,g.app,g.action,
    least(g.valid_until,(select m.valid_until from task_membership m
        where (m.project,m.tenant_ref,m.subject_ref,m.org_revision)=
              (g.project,g.tenant_ref,g.subject_ref,g.org_revision))) valid_until,
    g.revision,g.created_at
from feature_grant g
where not exists(select 1 from task_recovery r
    where (r.project,r.tenant_ref,r.app)=(g.project,g.tenant_ref,g.app)
    and (r.state<>'VERIFIED' or g.created_at<=r.verified_at))
and not exists(
    select 1 from (
        select m.org_revision,m.active,m.valid_until from task_membership m
        where (m.project,m.tenant_ref,m.subject_ref)=(g.project,g.tenant_ref,g.subject_ref)
        order by m.org_revision desc limit 1
    ) latest
    where not latest.active or latest.valid_until<=clock_timestamp()
       or latest.org_revision is distinct from g.org_revision
);
