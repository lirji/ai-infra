-- 对账后仅登记摘要及净额。工作者无修改冻结历史的入口，补收和冲销必须追加后继版。
create table task_charge_basis(
    project integer not null,
    tenant_ref text not null,
    app text not null,
    window_pin text not null,
    revision integer not null check(revision>0),
    predecessor text,
    source_pin text not null check(source_pin ~ '^[0-9a-f]{64}$'),
    basis_pin text not null check(basis_pin ~ '^[0-9a-f]{64}$'),
    through_at bigint not null check(through_at>=0),
    receipt text not null check(length(receipt) between 1 and 128),
    reason text not null check(length(btrim(reason)) between 1 and 128),
    request_count integer not null check(request_count>0),
    net_nano numeric(38,0) not null check(net_nano>=0),
    delta_nano numeric(38,0) not null,
    prepared_by name not null default session_user,
    frozen_by name,
    frozen_at timestamptz,
    primary key(project,tenant_ref,app,window_pin,revision),
    unique(project,tenant_ref,app,receipt),
    foreign key(project,window_pin) references task_value_snapshot(project,version),
    check((frozen_at is null)=(frozen_by is null) and frozen_by<>prepared_by)
);
comment on table task_charge_basis is '实付核对版和冻结后差额，原件及分摊清单由独立登记方归档';
comment on column task_charge_basis.project is '项目';
comment on column task_charge_basis.tenant_ref is '租户';
comment on column task_charge_basis.app is '应用';
comment on column task_charge_basis.window_pin is '工单核算快照版本';
comment on column task_charge_basis.revision is '从一连续递增的实付版本';
comment on column task_charge_basis.predecessor is '上版实付批摘要';
comment on column task_charge_basis.source_pin is '当前实付批摘要';
comment on column task_charge_basis.basis_pin is '订单集、费率、汇率、工时、分摊和审批的复核摘要';
comment on column task_charge_basis.through_at is '核算截止秒';
comment on column task_charge_basis.receipt is '本应用内一次性上游回执';
comment on column task_charge_basis.reason is '首版或调整原因';
comment on column task_charge_basis.request_count is '本次已核对的唯一请求数';
comment on column task_charge_basis.net_nano is '该版本实付净额，纳美元';
comment on column task_charge_basis.delta_nano is '相对上版增减额，纳美元';
comment on column task_charge_basis.prepared_by is '受信核算登录';
comment on column task_charge_basis.frozen_by is '独立复核登录，空值表示待审';
comment on column task_charge_basis.frozen_at is '独立复核冻结时刻';

create function prepare_task_charge(p integer,t text,a text,window_id text,basis text,prior text,why text,
                                     observation jsonb) returns text
language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare previous task_charge_basis; v integer; net numeric; pin text; proof text; cutoff_at bigint;
begin
    perform 1 from project where id=p and tenant=t for no key update;
    if not found or not exists(select from task_value_snapshot where project=p and tenant_ref=t and app=a
        and version=window_id and report->>'decision'='REVIEW') then raise exception 'CHARGE_SCOPE'; end if;
    if (jsonb_typeof(observation)='object' and observation-ARRAY['revision','through','knownNano','digest','receipt','requests']='{}'::jsonb
        and jsonb_typeof(observation->'requests')='number' and jsonb_typeof(observation->'revision')='number'
        and jsonb_typeof(observation->'through')='number' and jsonb_typeof(observation->'knownNano')='string'
        and observation->>'knownNano' ~ '^(0|[1-9][0-9]{0,37})$' and (observation->>'requests')::integer>0) is not true
        then raise exception 'CHARGE_INVALID'; end if;
    v:=(observation->>'revision')::integer;
    net:=(observation->>'knownNano')::numeric;
    cutoff_at:=(observation->>'through')::bigint;
    pin:=observation->>'digest';
    proof:=observation->>'receipt';
    select * into previous from task_charge_basis where project=p and tenant_ref=t and app=a
        and window_pin=window_id and revision=v;
    if found then
        if (previous.source_pin,previous.basis_pin,previous.predecessor,previous.net_nano,previous.through_at,
            previous.receipt,previous.reason,previous.request_count,previous.prepared_by) is distinct from
            (pin,basis,prior,net,cutoff_at,proof,why,(observation->>'requests')::integer,session_user) then raise exception 'CHARGE_CONFLICT'; end if;
        return case when previous.frozen_at is null then 'REVIEW' else 'FROZEN' end;
    end if;
    select * into previous from task_charge_basis where project=p and tenant_ref=t and app=a and window_pin=window_id
        order by revision desc limit 1;
    if prior is distinct from previous.source_pin or v is distinct from coalesce(previous.revision,0)+1
        or (found and (previous.frozen_at is null or cutoff_at<=previous.through_at))
        then raise exception 'CHARGE_SEQUENCE'; end if;
    insert into task_charge_basis(project,tenant_ref,app,window_pin,revision,predecessor,source_pin,basis_pin,
        through_at,receipt,reason,request_count,net_nano,delta_nano)
        values(p,t,a,window_id,v,prior,pin,basis,cutoff_at,proof,why,(observation->>'requests')::integer,net,net-coalesce(previous.net_nano,0));
    return 'REVIEW';
end $$;

create function freeze_task_charge(p integer,t text,a text,proof text,basis text,source_digest text,expected numeric)
returns boolean language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare row_data task_charge_basis;
begin
    perform 1 from project where id=p and tenant=t for no key update;
    if not found then return false; end if;
    select * into row_data from task_charge_basis where project=p and tenant_ref=t and app=a and receipt=proof
        and basis_pin=basis and source_pin=source_digest and net_nano=expected and prepared_by<>session_user for update;
    if not found then return false; end if;
    if row_data.frozen_by is not null then return row_data.frozen_by=session_user; end if;
    update task_charge_basis set frozen_by=session_user,frozen_at=clock_timestamp()
        where project=p and tenant_ref=t and app=a and receipt=proof;
    insert into event_outbox(project,topic,reference) values(p,'TASK_CHARGE_FROZEN',proof);
    return true;
end $$;
revoke all on function prepare_task_charge(integer,text,text,text,text,text,text,jsonb) from public;
revoke all on function freeze_task_charge(integer,text,text,text,text,text,numeric) from public;
