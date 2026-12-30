-- 按应用整体切换队列投影。登记后无匹配队列或成员修订时拒绝，不回落至全应用。
create table task_queue_scope (
    project integer not null references project(id),
    tenant_ref varchar(128) not null,
    app varchar(128) not null,
    revision bigint not null check(revision>0),
    receipt uuid not null unique,
    fingerprint text not null,
    primary key(project,tenant_ref,app)
);
comment on table task_queue_scope is '受控工单队列当前完整版本，空快照表示停用';
comment on column task_queue_scope.project is '应用项目';
comment on column task_queue_scope.tenant_ref is '项目租户';
comment on column task_queue_scope.app is '应用标识';
comment on column task_queue_scope.revision is '逐版递增的权威修订';
comment on column task_queue_scope.receipt is '来源审批回执';
comment on column task_queue_scope.fingerprint is '完整队列和成员分配的摘要';

create table task_queue_entry (
    project integer not null, tenant_ref varchar(128) not null, app varchar(128) not null,
    task_id uuid not null, queue_ref text not null check(length(queue_ref) between 1 and 128),
    primary key(project,task_id),
    foreign key(project,tenant_ref,app) references task_queue_scope,
    foreign key(project,task_id) references task_identity(project,id)
);
comment on table task_queue_entry is '每份工单唯一的受控队列归属';
comment on column task_queue_entry.project is '工单项目';
comment on column task_queue_entry.tenant_ref is '所属租户';
comment on column task_queue_entry.app is '所属应用';
comment on column task_queue_entry.task_id is '不可变工单标识';
comment on column task_queue_entry.queue_ref is '来源队列标识';

create table task_queue_agent (
    project integer not null, tenant_ref varchar(128) not null, app varchar(128) not null,
    subject_ref varchar(128) not null, org_revision bigint not null,
    queue_ref text not null check(length(queue_ref) between 1 and 128),
    primary key(project,tenant_ref,app,subject_ref,queue_ref),
    foreign key(project,tenant_ref,app) references task_queue_scope,
    foreign key(project,tenant_ref,subject_ref,org_revision) references task_membership
);
comment on table task_queue_agent is '绑定组织身份修订的队列处理人';
comment on column task_queue_agent.project is '授权项目';
comment on column task_queue_agent.tenant_ref is '授权租户';
comment on column task_queue_agent.app is '应用范围';
comment on column task_queue_agent.subject_ref is '登录映射';
comment on column task_queue_agent.org_revision is '登记时有效的组织修订';
comment on column task_queue_agent.queue_ref is '获准队列';

create function publish_task_queues(p integer,tenant_id text,application text,ver bigint,ticket uuid,
                                    entries jsonb,agents jsonb) returns bigint
language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare current_scope task_queue_scope; pin text; affected integer;
begin
    if entries is null or agents is null or jsonb_typeof(entries)<>'array' or jsonb_typeof(agents)<>'array'
       or jsonb_array_length(entries)>100000 or jsonb_array_length(agents)>10000
       or application is null or application !~ '^[a-zA-Z0-9_.:-]{1,128}$' then raise exception 'QUEUE_INPUT'; end if;
    pin:=encode(sha256(convert_to(jsonb_build_array(entries,agents)::text,'UTF8')),'hex');
    perform 1 from project where id=p and tenant=tenant_id for no key update;
    if not found then raise exception 'QUEUE_SCOPE'; end if;
    select * into current_scope from task_queue_scope where project=p and tenant_ref=tenant_id and app=application;
    if found and current_scope.receipt=ticket then
        if current_scope.revision is distinct from ver or current_scope.fingerprint<>pin then
            raise exception 'QUEUE_CONFLICT';
        end if;
        return ver;
    end if;
    if ver is distinct from coalesce(current_scope.revision,0)+1 then raise exception 'QUEUE_STALE'; end if;
    insert into task_queue_scope values(p,tenant_id,application,ver,ticket,pin)
      on conflict(project,tenant_ref,app) do update set revision=excluded.revision,receipt=excluded.receipt,
                                                       fingerprint=excluded.fingerprint;
    delete from task_queue_entry where project=p and tenant_ref=tenant_id and app=application;
    delete from task_queue_agent where project=p and tenant_ref=tenant_id and app=application;
    insert into task_queue_entry
      select p,tenant_id,application,t.id,x.queue from jsonb_to_recordset(entries) x(task uuid,queue text)
      join visible_task_identity t on t.project=p and t.tenant_ref=tenant_id and t.app=application and t.id=x.task;
    get diagnostics affected=row_count;
    if affected<>jsonb_array_length(entries) then raise exception 'QUEUE_TASK_SCOPE'; end if;
    insert into task_queue_agent
      select p,tenant_id,application,m.subject_ref,m.org_revision,x.queue
      from jsonb_to_recordset(agents) x(actor text,revision bigint,queue text)
      join impact_voter m on m.project=p and m.tenant_ref=tenant_id and m.subject_ref=x.actor and m.org_revision=x.revision;
    get diagnostics affected=row_count;
    if affected<>jsonb_array_length(agents) then raise exception 'QUEUE_MEMBER_SCOPE'; end if;
    -- 旧游标、技能绑定、执行许可和核查作业均绑定创建时间。换版不得带旧上下文穿越。
    update feature_grant set created_at=clock_timestamp()
     where project=p and tenant_ref=tenant_id and app=application
       and action in ('TASK_READ','CASE_REVIEW','SKILL_RUN','EVAL_RUN');
    insert into event_outbox(project,topic,reference) values(p,'TASK_QUEUE_CHANGED',ticket::text);
    return ver;
end $$;
revoke execute on function publish_task_queues(integer,text,text,bigint,uuid,jsonb,jsonb) from public;

-- 仅在应用权限和工单可见性判断之外进一步缩小范围。调岗后重授功能权限不继承原队列。
create function task_in_queue(p integer,tenant_id text,application text,actor text,task uuid)
returns boolean language sql stable as $$
    select not exists(select from public.task_queue_scope s where s.project=p and s.tenant_ref=tenant_id and s.app=application)
    or exists(select from public.task_queue_entry e join public.task_queue_agent a using(project,tenant_ref,app,queue_ref)
              join public.impact_voter m using(project,tenant_ref,subject_ref,org_revision)
              where e.project=p and e.tenant_ref=tenant_id and e.app=application and e.task_id=task and a.subject_ref=actor)
$$;

-- 授权签发后范围变化由创建时间阻断，范围内的新票仍需在生效事务核对工单归属。
create function guard_execution_queue() returns trigger language plpgsql security definer
set search_path=pg_catalog,public,pg_temp as $$
begin
    if not exists(select from execution_hold h join task_identity t on t.project=h.project and t.id=h.task_id
        where h.project=new.project and h.tenant_ref=new.tenant_ref and h.intent=new.intent and h.attempt=new.attempt
          and t.app=new.app and task_in_queue(t.project,t.tenant_ref,t.app,new.subject_ref,t.id))
    then raise exception 'ADMISSION_DENIED'; end if;
    return new;
end $$;
create trigger guard_execution_queue before update of admitted_at on execution_permit
    for each row when(old.admitted_at is null and new.admitted_at is not null) execute function guard_execution_queue();

create or replace view skill_permissions as
select t.project,t.id task_id,t.tenant_ref,t.app,t.task_ref,r.subject_ref actor,
       r.revision grant_revision,r.created_at grant_created,
       a.skill_stamp task_stamp,b.skill_stamp run_stamp,least(r.valid_until,s.valid_until) valid_until
from visible_task_identity t
join project p on p.id=t.project and p.tenant=t.tenant_ref
join task_live_grant r on r.project=t.project and r.tenant_ref=t.tenant_ref and r.app=t.app and r.action='TASK_READ'
join task_live_grant s on (s.project,s.tenant_ref,s.app,s.subject_ref)=(r.project,r.tenant_ref,r.app,r.subject_ref)
    and s.action='SKILL_RUN'
join feature_grant a on (a.project,a.tenant_ref,a.app,a.subject_ref,a.action)=(r.project,r.tenant_ref,r.app,r.subject_ref,r.action)
join feature_grant b on (b.project,b.tenant_ref,b.app,b.subject_ref,b.action)=(s.project,s.tenant_ref,s.app,s.subject_ref,s.action)
where least(r.valid_until,s.valid_until)>clock_timestamp()
  and task_in_queue(t.project,t.tenant_ref,t.app,r.subject_ref,t.id);
