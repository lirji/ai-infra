-- 只登记任务专属的派生副本。共享原件不得作为某一工单的待删除对象。
create table task_derivation (
    project integer not null references project(id),
    tenant_ref varchar(128) not null,
    app varchar(128) not null,
    task_ref varchar(128) not null,
    store varchar(64) not null check(store ~ '^[A-Z][A-Z0-9_]{0,63}$'),
    object_ref varchar(128) not null check(object_ref<>''),
    object_revision bigint not null check(object_revision>0),
    owner_ref varchar(128) not null check(owner_ref<>''),
    primary key(project,tenant_ref,app,store,object_ref,object_revision)
);
create index task_derivation_source on task_derivation(project,tenant_ref,app,task_ref);
comment on table task_derivation is '任务专属派生副本登记，只含定位引用';
comment on column task_derivation.project is '来源项目';
comment on column task_derivation.tenant_ref is '来源租户';
comment on column task_derivation.app is '来源应用';
comment on column task_derivation.task_ref is '来源工单引用';
comment on column task_derivation.store is '受控存储编码';
comment on column task_derivation.object_ref is '存储内对象引用';
comment on column task_derivation.object_revision is '不可变对象修订';
comment on column task_derivation.owner_ref is '复查责任方';

create function guard_task_derivation() returns trigger language plpgsql security invoker
set search_path=pg_catalog,public,pg_temp as $$
begin
    if tg_op<>'INSERT' then raise exception 'DERIVATION_IMMUTABLE'; end if;
    perform id from project where id=new.project and tenant=new.tenant_ref for no key update;
    if not found or not exists(select 1 from visible_task_identity where project=new.project
        and tenant_ref=new.tenant_ref and app=new.app and task_ref=new.task_ref) then
        raise exception 'DERIVATION_BLOCKED';
    end if;
    return new;
end;
$$;
create trigger protect_task_derivation before insert or update or delete on task_derivation
for each row execute function guard_task_derivation();

create table task_purge_inventory (
    request_id uuid primary key references task_block(request_id),
    manifest_ref varchar(128) not null check(manifest_ref<>''),
    expected integer not null check(expected between 1 and 10000),
    sealed_at timestamptz not null default clock_timestamp(),
    sealed_by text not null default session_user
);
comment on table task_purge_inventory is '与独立清单核对后的删除范围';
comment on column task_purge_inventory.request_id is '原始阻断指令';
comment on column task_purge_inventory.manifest_ref is '独立清单归档引用';
comment on column task_purge_inventory.expected is '确认目标数';
comment on column task_purge_inventory.sealed_at is '核对时刻';
comment on column task_purge_inventory.sealed_by is '核对作业身份';

create table task_purge_receipt (
    receipt_id uuid primary key,
    request_id uuid not null references task_purge_inventory(request_id),
    store varchar(64) not null,
    object_ref varchar(128) not null,
    object_revision bigint not null,
    disposition text not null check(disposition in ('PURGED','RESTRICTED_PENDING_EXPIRY')),
    evidence_ref varchar(128) not null check(evidence_ref<>''),
    recheck_at timestamptz,
    recorded_at timestamptz not null default clock_timestamp(),
    recorded_by text not null default session_user,
    unique(request_id,store,object_ref,object_revision,disposition),
    check((disposition='RESTRICTED_PENDING_EXPIRY')=(recheck_at is not null))
);
create index task_purge_due on task_purge_receipt(recheck_at) where recheck_at is not null;
comment on table task_purge_receipt is '逐存储逐对象的原始处置回执，保留记录不抵销删除要求';
comment on column task_purge_receipt.receipt_id is '存储签发的全局回执号';
comment on column task_purge_receipt.request_id is '原始阻断指令';
comment on column task_purge_receipt.store is '受控存储编码';
comment on column task_purge_receipt.object_ref is '被处置的目标';
comment on column task_purge_receipt.object_revision is '实际被处置的版本';
comment on column task_purge_receipt.disposition is '清除或保留隔离';
comment on column task_purge_receipt.evidence_ref is '源系统存证引用';
comment on column task_purge_receipt.recheck_at is '保留到期复核时间';
comment on column task_purge_receipt.recorded_at is '接收时间';
comment on column task_purge_receipt.recorded_by is '登记作业身份';

create table task_purge_review (
    request_id uuid primary key references task_purge_inventory(request_id),
    evidence_ref varchar(128) not null check(evidence_ref<>''),
    verified_by text not null default session_user,
    verified_at timestamptz not null default clock_timestamp()
);
comment on table task_purge_review is '独立核对全部已登记目标后的结案记录';
comment on column task_purge_review.request_id is '原始阻断指令';
comment on column task_purge_review.evidence_ref is '独立反查证据引用';
comment on column task_purge_review.verified_by is '独立复核作业身份';
comment on column task_purge_review.verified_at is '结案时间';

create view task_purge_targets as
select b.request_id,d.store,d.object_ref,d.object_revision,d.owner_ref,
       case when p.receipt_id is not null then 'PURGED'
            when h.receipt_id is not null then 'RESTRICTED_PENDING_EXPIRY' else 'PENDING' end disposition,
       case when p.receipt_id is null then h.recheck_at end recheck_at
from task_block b join task_derivation d using(project,tenant_ref,app,task_ref)
left join task_purge_receipt p on p.request_id=b.request_id and p.store=d.store and p.object_ref=d.object_ref
  and p.object_revision=d.object_revision and p.disposition='PURGED'
left join task_purge_receipt h on h.request_id=b.request_id and h.store=d.store and h.object_ref=d.object_ref
  and h.object_revision=d.object_revision and h.disposition='RESTRICTED_PENDING_EXPIRY';

create view task_purge_status as
select b.project,b.tenant_ref,b.app,b.request_id,
    case when i.request_id is null then 'BLOCKED'
         when count(t.store)<>i.expected then 'INVENTORY_CONFLICT'
         when count(t.store) filter(where t.disposition='PURGED')<>i.expected then 'PURGING'
         when v.request_id is null then 'VERIFYING' else 'CLOSED' end state,
    count(t.store) targets,count(t.store) filter(where t.disposition='PURGED') purged,
    count(t.store) filter(where t.recheck_at<=now()) overdue
from task_block b left join task_purge_inventory i using(request_id)
left join task_purge_review v on v.request_id=b.request_id
left join task_purge_targets t on t.request_id=b.request_id
group by b.project,b.tenant_ref,b.app,b.request_id,i.request_id,i.expected,v.request_id;

create table task_purge_grant (
    project integer not null references project(id),
    tenant_ref varchar(128) not null,
    app varchar(128) not null,
    actor text not null,
    duty text not null check(duty in ('SEAL','RECORD','VERIFY')),
    valid_until timestamptz not null,
    primary key(project,tenant_ref,app,actor,duty)
);
comment on table task_purge_grant is '按数据库登录身份与应用限定核销操作，默认空';
comment on column task_purge_grant.project is '授权项目';
comment on column task_purge_grant.tenant_ref is '授权租户';
comment on column task_purge_grant.app is '授权应用';
comment on column task_purge_grant.actor is '独立数据库登录身份';
comment on column task_purge_grant.duty is '核对清单、登记处置或独立复核';
comment on column task_purge_grant.valid_until is '失效时刻';

-- 清单核对、处置和复核按阻断指令串行，失败不影响已经单独提交的读取阻断。
create function task_purge_command(p integer, tenant_id text, application text, request uuid, command jsonb)
returns text language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare op text:=command->>'action'; ev text:=command->>'evidenceRef'; items jsonb;
        ticket uuid; target text; location text; rev bigint; deadline timestamptz; status text; expires timestamptz;
begin
    select valid_until into expires from task_purge_grant g where g.project=p and g.tenant_ref=tenant_id and g.app=application
        and g.actor=session_user and g.valid_until>clock_timestamp()
        and g.duty=case when op in ('SEAL','VERIFY') then op else 'RECORD' end for share;
    if not found then raise exception 'PURGE_DENIED'; end if;
    perform 1 from task_block b join project pr on pr.id=b.project and pr.tenant=b.tenant_ref
      where b.project=p and b.tenant_ref=tenant_id and b.app=application and b.request_id=request for update of b for share of pr;
    if not found or nullif(trim(ev),'') is null then raise exception 'PURGE_SCOPE'; end if;
    if expires<=clock_timestamp() then raise exception 'PURGE_DENIED'; end if;
    if jsonb_typeof(command->'evidenceRef') is distinct from 'string'
        or command - (case op when 'SEAL' then array['action','evidenceRef','targets']
            when 'VERIFY' then array['action','evidenceRef']
            else array['action','evidenceRef','store','objectRef','revision','receiptId','recheckAt'] end) <> '{}'::jsonb
        then raise exception 'PURGE_FORMAT'; end if;
    select state into strict status from task_purge_status where request_id=request;
    if op='SEAL' then
        select jsonb_agg(jsonb_build_object('store',store,'objectRef',object_ref,'revision',object_revision,
            'ownerRef',owner_ref) order by store,object_ref,object_revision) into items
            from task_purge_targets where request_id=request;
        if items is null or jsonb_typeof(command->'targets') is distinct from 'array'
          or jsonb_array_length(items)<>jsonb_array_length(command->'targets')
          or not (items @> (command->'targets') and items <@ (command->'targets')) then
            raise exception 'PURGE_INVENTORY';
        end if;
        insert into task_purge_inventory(request_id,manifest_ref,expected) values(request,ev,jsonb_array_length(items))
            on conflict do nothing;
        if not exists(select 1 from task_purge_inventory where request_id=request and manifest_ref=ev)
          then raise exception 'PURGE_CONFLICT'; end if;
    elsif op in ('PURGED','RESTRICTED_PENDING_EXPIRY') then
        ticket:=(command->>'receiptId')::uuid;
        target:=command->>'objectRef';
        location:=command->>'store';
        rev:=(command->>'revision')::bigint;
        deadline:=(command->>'recheckAt')::timestamptz;
        if exists(select 1 from task_purge_receipt where receipt_id=ticket and request_id=request
            and object_ref=target and store=location and object_revision=rev and disposition=op
            and evidence_ref=ev and recheck_at is not distinct from deadline) then return status; end if;
        if status<>'PURGING' or not exists(select 1 from task_purge_targets where request_id=request
            and object_ref=target and store=location and object_revision=rev and disposition<>'PURGED')
            or (op='RESTRICTED_PENDING_EXPIRY' and (deadline is null or not isfinite(deadline) or deadline<=clock_timestamp()))
            then raise exception 'PURGE_TARGET'; end if;
        insert into task_purge_receipt(receipt_id,request_id,store,object_ref,object_revision,disposition,evidence_ref,recheck_at)
        values(ticket,request,location,target,rev,op,ev,deadline);
    elsif op='VERIFY' then
        if status='CLOSED' and exists(select 1 from task_purge_review where request_id=request and evidence_ref=ev
            and verified_by=session_user) then return status; end if;
        if status<>'VERIFYING' or exists(select 1 from task_purge_receipt where request_id=request
          and (recorded_by=session_user or evidence_ref=ev)) or exists(select 1 from task_purge_inventory
          where request_id=request and (sealed_by=session_user or manifest_ref=ev)) then
            raise exception 'PURGE_INDEPENDENCE';
        end if;
        insert into task_purge_review(request_id,evidence_ref) values(request,ev);
    else raise exception 'PURGE_ACTION';
    end if;
    select state into strict status from task_purge_status where request_id=request;
    return status;
end;
$$;
revoke execute on function task_purge_command(integer,text,text,uuid,jsonb) from public;
comment on function task_purge_command(integer,text,text,uuid,jsonb) is '按当前租户和原删除指令记录独立清单、处置及复查';
