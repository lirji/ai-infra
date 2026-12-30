-- 父操作按会话消息及来源变更推进，禁止退回上一代。仅保存摘要，不保存对话正文。
create table context_parent (
    project integer not null references project(id),
    tenant_ref varchar(128) not null,
    parent_id uuid not null,
    task_id uuid not null,
    actor varchar(128) not null,
    revision bigint not null check(revision>0),
    source_digest text not null check(source_digest ~ '^[0-9a-f]{64}$'),
    primary key(project,tenant_ref,parent_id),
    foreign key(project,task_id) references task_identity(project,id)
);
comment on table context_parent is '私有上下文当前会话及来源版本';
comment on column context_parent.project is '项目';
comment on column context_parent.tenant_ref is '租户';
comment on column context_parent.parent_id is '父操作';
comment on column context_parent.task_id is '原工单';
comment on column context_parent.actor is '私有会话登录映射';
comment on column context_parent.revision is '消息或来源变化后递增的代际';
comment on column context_parent.source_digest is '输入、用途及依赖水位的规范摘要';

create function advance_context(p integer,t text,parent uuid,task uuid,subject text,ver bigint,pin text)
returns bigint language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare prior context_parent;
begin
    perform 1 from project where id=p and tenant=t for no key update;
    if not found or not exists(select from skill_permissions where project=p and tenant_ref=t and task_id=task and actor=subject)
        then raise exception 'CONTEXT_SCOPE'; end if;
    select * into prior from context_parent where project=p and tenant_ref=t and parent_id=parent;
    if not found then
        if ver is distinct from 1 then raise exception 'CONTEXT_CONFLICT'; end if;
        insert into context_parent values(p,t,parent,task,subject,ver,pin);
    elsif (prior.task_id,prior.actor) is distinct from (task,subject) then raise exception 'CONTEXT_SCOPE';
    elsif (prior.revision,prior.source_digest) is not distinct from (ver,pin) then return ver;
    elsif ver=prior.revision+1 then
        update context_parent set revision=ver,source_digest=pin where project=p and tenant_ref=t and parent_id=parent;
    else raise exception 'CONTEXT_CONFLICT'; end if;
    return ver;
end $$;
revoke execute on function advance_context(integer,text,uuid,uuid,text,bigint,text) from public;

create table context_child (
    project integer not null, tenant_ref varchar(128) not null, parent_id uuid not null,
    revision bigint not null, strategy text not null check(strategy in ('SUMMARY','RECALL')),
    intent uuid not null, attempt integer not null check(attempt=1),
    task_stamp uuid not null, run_stamp uuid not null,
    primary key(project,tenant_ref,parent_id,revision,strategy),
    unique(project,tenant_ref,intent),
    foreign key(project,tenant_ref,parent_id) references context_parent,
    foreign key(project,tenant_ref,intent,attempt) references execution_hold
);
comment on table context_child is '每个父修订和策略唯一的计费映射，查单复用原意图';
comment on column context_child.project is '项目';
comment on column context_child.tenant_ref is '租户';
comment on column context_child.parent_id is '父操作';
comment on column context_child.revision is '预留时会话修订';
comment on column context_child.strategy is '摘要或召回';
comment on column context_child.intent is '独立子请求计费键';
comment on column context_child.attempt is '仅允许首笔尝试';
comment on column context_child.task_stamp is '原读取授权代际';
comment on column context_child.run_stamp is '原执行授权代际';

create function reserve_context(p integer,t text,parent uuid,ver bigint,pin text,kind text,
                                trial_id uuid,child uuid,payload text,amount bigint)
returns text language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare head context_parent; access_row skill_permissions; status text;
begin
    perform 1 from project where id=p and tenant=t for no key update;
    if not found then raise exception 'CONTEXT_SCOPE'; end if;
    select * into head from context_parent where project=p and tenant_ref=t and parent_id=parent
        and revision=ver and source_digest=pin;
    if not found then raise exception 'CONTEXT_CONFLICT'; end if;
    select * into access_row from skill_permissions where project=p and tenant_ref=t
        and task_id=head.task_id and actor=head.actor;
    if not found then raise exception 'CONTEXT_SCOPE'; end if;
    if exists(select from context_child where project=p and tenant_ref=t and parent_id=parent
              and revision=ver and strategy=kind and intent=child) then
        return reserve_execution(p,t,head.task_id,trial_id,child,1,payload,amount);
    end if;
    -- 新修订也不得绕开未知费用，先按原键查单。
    if exists(select from context_child c join execution_hold h using(project,tenant_ref,intent,attempt)
              where c.project=p and c.tenant_ref=t and c.parent_id=parent and h.receipt is null)
        then raise exception 'CONTEXT_PENDING'; end if;
    status:=reserve_execution(p,t,head.task_id,trial_id,child,1,payload,amount);
    if status<>'RESERVED' then raise exception 'CONTEXT_CONFLICT'; end if;
    insert into context_child values(p,t,parent,ver,kind,child,1,access_row.task_stamp,access_row.run_stamp);
    return status;
end $$;
revoke execute on function reserve_context(integer,text,uuid,bigint,text,text,uuid,uuid,text,bigint) from public;

-- 旧子请求可按 V67 无条件对原账核销。这里只判断当前是否可继续使用其结果。
create view current_context_charge as
select c.project,c.tenant_ref,c.parent_id,c.revision,c.strategy,c.intent,c.attempt,b.actor,
       h.request_digest,h.receipt,h.actual,a.admitted_at
from context_child c join context_parent b using(project,tenant_ref,parent_id,revision)
join execution_hold h using(project,tenant_ref,intent,attempt)
join execution_permit a using(project,tenant_ref,intent,attempt)
join skill_permissions s on s.project=c.project and s.tenant_ref=c.tenant_ref and s.task_id=b.task_id
    and s.actor=b.actor and s.task_stamp=c.task_stamp and s.run_stamp=c.run_stamp
join execution_switch e on e.channel='PAID' and e.enabled and e.generation=h.switch_generation
where a.action='SKILL_RUN' and a.subject_ref=b.actor and a.canceled_at is null
  and (h.actual is null or h.actual<=h.ceiling);

create function check_context_charge() returns trigger language plpgsql security definer
set search_path=pg_catalog,public,pg_temp as $$
begin
    if exists(select from context_child where project=new.project and tenant_ref=new.tenant_ref and intent=new.intent)
       and not exists(select from current_context_charge where project=new.project and tenant_ref=new.tenant_ref
                      and intent=new.intent and attempt=new.attempt)
       then raise exception 'CONTEXT_STALE'; end if;
    return new;
end $$;
create trigger check_context_charge before update of admitted_at on execution_permit
    for each row when(old.admitted_at is null and new.admitted_at is not null) execute function check_context_charge();

alter table context_child add column result_digest text check(result_digest ~ '^[0-9a-f]{64}$');
comment on column context_child.result_digest is '经执行者确认并绑定结算回执的结果摘要，空值不可使用';

-- 结算与提交结果分开调用。凭据过期或修订竞争仅拒绝结果，不回滚已提交的费用。
create function publish_context_result(approval uuid,worker_epoch bigint,evidence uuid,result_pin text)
returns text language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare permit execution_permit;
begin
    perform 1 from project p join execution_permit a on p.id=a.project and p.tenant=a.tenant_ref
        where a.ticket=approval and a.worker=session_user for no key update of p;
    if not found then raise exception 'CONTEXT_SCOPE'; end if;
    select * into strict permit from execution_permit where ticket=approval for update;
    if permit.epoch is distinct from worker_epoch or permit.lease_until<=clock_timestamp()
       or result_pin is null or not exists(select from current_context_charge where project=permit.project
               and tenant_ref=permit.tenant_ref and intent=permit.intent and attempt=permit.attempt
               and admitted_at is not null and receipt=evidence)
       then return 'STALE'; end if;
    update context_child set result_digest=result_pin where project=permit.project and tenant_ref=permit.tenant_ref
        and intent=permit.intent and result_digest is null;
    if found then
        insert into event_outbox(project,topic,reference) values(permit.project,'CONTEXT_READY',permit.intent::text);
    elsif not exists(select from context_child where project=permit.project and tenant_ref=permit.tenant_ref
                      and intent=permit.intent and result_digest=result_pin)
        then raise exception 'CONTEXT_CONFLICT'; end if;
    return 'READY';
end $$;
revoke execute on function publish_context_result(uuid,bigint,uuid,text) from public;

create view usable_context_result as
select a.*,c.result_digest from current_context_charge a join context_child c using(project,tenant_ref,intent,attempt)
where a.receipt is not null and a.admitted_at is not null and c.result_digest is not null;
