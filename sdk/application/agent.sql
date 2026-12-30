-- 仅安装到隔离业务工作流库。应用先执行计划检查，再由登记身份写入冻结节点及领域意图。
create table run_checkpoint(
    tenant text not null, run_id uuid not null, task_id uuid not null, subject_ref text not null,
    plan_digest text not null check(plan_digest ~ '^[a-f0-9]{64}$'), plan_revision int not null check(plan_revision in (1,2)),
    authority bigint not null check(authority>0),enabled boolean not null default true,
    deadline timestamptz not null check(isfinite(deadline)), epoch bigint not null default 0,
    owner_ref uuid, lease_until timestamptz, cap numeric(38,0) not null check(cap>=0),
    reserved numeric(38,0) not null default 0 check(reserved>=0), spent numeric(38,0) not null default 0 check(spent>=0),
    registration text check(registration ~ '^[a-f0-9]{64}$'),
    primary key(tenant,run_id), unique(tenant,task_id,plan_revision),
    check(reserved+spent<=cap)
);
create table tool_operation(
    tenant text not null,run_id uuid not null,operation_id uuid not null,
    step smallint not null check(step between 1 and 12),requires smallint[] not null default '{}',
    tool text not null,tool_version text not null,effect text not null check(effect in ('READ','WRITE')),
    binding text not null check(binding ~ '^[a-f0-9]{64}$'),authority bigint not null, ceiling numeric(38,0) not null check(ceiling>=0),
    state text not null default 'PROPOSED' check(state in ('PROPOSED','CONFIRMED','DISPATCHED','UNKNOWN','SUCCEEDED','FAILED','DENIED')),
    ticket uuid unique, valid_until timestamptz, epoch bigint, dispatched timestamptz,
    primary key(tenant,operation_id),unique(tenant,run_id,step),foreign key(tenant,run_id) references run_checkpoint,
    check(array_position(requires,null) is null and 0<all(requires) and step>all(requires)),
    check((ticket is null)=(valid_until is null)),
    check(state not in ('CONFIRMED','DISPATCHED','UNKNOWN','SUCCEEDED','FAILED') or effect='READ' or ticket is not null)
);
-- 业务方分配的意图序号独立于计划、参数及执行者。重投永久引用原号。
create table intent_reservation(
    tenant text not null, object_ref text not null, action_code text not null, business_seq bigint not null check(business_seq>0),
    operation_id uuid not null,primary key(tenant,object_ref,action_code,business_seq),
    unique(tenant,operation_id),foreign key(tenant,operation_id) references tool_operation
);
-- 领域方在同一业务事务中核验派发并写回。工作流执行者不能填报自己的成功回执。
create table tool_receipt(
    tenant text not null,operation_id uuid not null,binding text not null,domain_version bigint not null check(domain_version>0),
    result_ref uuid not null,state text not null check(state in ('SUCCEEDED','FAILED')),
    writes integer not null check(writes in (0,1)),nano numeric(38,0) not null check(nano>=0),
    primary key(tenant,operation_id),unique(tenant,result_ref),foreign key(tenant,operation_id) references tool_operation
);

-- 固定所有不随进度变化的字段。登记方审核后封口，不能在确认后换工具、意图或前置条件。
comment on column run_checkpoint.registration is '独立登记方封口后的完整执行定义摘要';
create function operation_definition(t text,r uuid) returns text language sql stable as $$
    select encode(sha256(convert_to(jsonb_build_array(c.tenant,c.run_id,c.task_id,c.subject_ref,c.plan_digest,c.plan_revision,
        c.authority,extract(epoch from c.deadline),c.cap,
        (select jsonb_agg(jsonb_build_array(o.operation_id,o.step,o.requires,o.tool,o.tool_version,o.effect,
            o.binding,o.authority,o.ceiling,i.object_ref,i.action_code,i.business_seq) order by o.step)
         from tool_operation o left join intent_reservation i using(tenant,operation_id)
         where o.tenant=t and o.run_id=r))::text,'UTF8')),'hex')
    from run_checkpoint c where c.tenant=t and c.run_id=r
$$;

create function seal_run(t text,r uuid,plan text) returns text language plpgsql as $$
declare cp run_checkpoint; pin text;
begin
    select * into strict cp from run_checkpoint where tenant=t and run_id=r for update;
    if cp.plan_digest is distinct from plan or cp.epoch<>0 or cp.registration is not null
        or cp.spent<>0 or cp.reserved<>0 or not cp.enabled or cp.deadline<=clock_timestamp()
        or not exists(select from tool_operation where tenant=t and run_id=r)
        -- 同一规范意图换步骤号或换计划号仍然没有进展，和离线清单一样拒绝再次派发。
        or exists(select from tool_operation o join run_checkpoint c using(tenant,run_id)
                  where c.tenant=t and c.task_id=cp.task_id and (o.run_id=r or o.state='SUCCEEDED')
                  group by o.binding having count(*)>1)
        or (select sum(ceiling) from tool_operation where tenant=t and run_id=r)>cp.cap
        or exists(select from tool_operation o where o.tenant=t and o.run_id=r and
          (o.state<>'PROPOSED' or o.authority<>cp.authority or o.ticket is not null
           or (o.effect='WRITE')<>exists(select from intent_reservation i where i.tenant=t and i.operation_id=o.operation_id)
           or exists(select from unnest(o.requires) dep where not exists(
               select from tool_operation d where d.tenant=t and d.run_id=r and d.step=dep))))
        then raise exception 'PLAN_INVALID'; end if;
    pin:=operation_definition(t,r);
    update run_checkpoint set registration=pin where tenant=t and run_id=r;
    return pin;
end $$;
revoke all on function seal_run(text,uuid,text),operation_definition(text,uuid) from public;

-- 先锁运行再锁节点。过期的已派发操作统一转查单，不能被新主再次派发。
create function claim_run(t text,r uuid,worker uuid,plan text) returns bigint language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare cp run_checkpoint;
begin
    select * into strict cp from run_checkpoint where tenant=t and run_id=r for update;
    if cp.registration is distinct from operation_definition(t,r) or worker is null or cp.plan_digest is distinct from plan or not cp.enabled or cp.deadline<=clock_timestamp()
       or cp.lease_until>clock_timestamp() then raise exception 'RUN_UNAVAILABLE'; end if;
    update tool_operation set state='UNKNOWN' where tenant=t and run_id=r and state='DISPATCHED';
    update run_checkpoint set epoch=epoch+1,owner_ref=worker,lease_until=least(deadline,clock_timestamp()+interval '60 seconds')
      where tenant=t and run_id=r returning epoch into cp.epoch;
    return cp.epoch;
end $$;

create function confirm_write(t text,r uuid,op uuid,actor text,h text,token_id uuid,until_at timestamptz)
returns boolean language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare cp run_checkpoint;
begin
    select * into strict cp from run_checkpoint where tenant=t and run_id=r for update;
    if cp.registration is distinct from operation_definition(t,r) or not cp.enabled or cp.subject_ref is distinct from actor or token_id is null or until_at is null
        or until_at>cp.deadline or until_at<=clock_timestamp() then return false; end if;
    update tool_operation o set ticket=token_id,valid_until=until_at,state='CONFIRMED'
      where o.tenant=t and o.run_id=r and o.operation_id=op and o.binding=h and o.authority=cp.authority and o.effect='WRITE'
        and exists(select from intent_reservation where tenant=t and operation_id=op)
        and (o.state='PROPOSED' or (o.state='CONFIRMED' and o.ticket=token_id and o.valid_until=until_at));
    return found;
end $$;

-- 写入独占一个运行，只读最多并发两个。未知、失败或无有效回执的依赖不得推进。
create function dispatch_step(t text,r uuid,op uuid,worker uuid,e bigint,h text,token_id uuid)
returns boolean language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare cp run_checkpoint; node tool_operation; busy int;
begin
    select * into strict cp from run_checkpoint where tenant=t and run_id=r for update;
    select * into strict node from tool_operation where tenant=t and run_id=r and operation_id=op for update;
    if cp.registration is distinct from operation_definition(t,r) or not cp.enabled or cp.owner_ref is null or cp.owner_ref is distinct from worker or cp.epoch is distinct from e
       or cp.lease_until<=clock_timestamp() or cp.deadline<=clock_timestamp()
       or node.authority<>cp.authority or node.binding is distinct from h or cp.reserved+cp.spent+node.ceiling>cp.cap
       or node.ticket is distinct from token_id then return false; end if;
    if node.effect='WRITE' then
        if node.state<>'CONFIRMED' or node.valid_until<=clock_timestamp()
            or not exists(select from intent_reservation where tenant=t and operation_id=op) then return false; end if;
    elsif node.state<>'PROPOSED' then return false; end if;
    if exists(select from unnest(node.requires) dep where not exists(
        select from tool_operation p join tool_receipt a using(tenant,operation_id)
        where p.tenant=t and p.run_id=r and p.step=dep and p.state='SUCCEEDED' and a.state=p.state and p.binding=a.binding))
        or exists(select from tool_operation where tenant=t and run_id=r and
            (state in ('UNKNOWN','FAILED','DENIED') or (state='DISPATCHED' and effect='WRITE'))) then return false; end if;
    select count(*) into busy from tool_operation where tenant=t and run_id=r and state='DISPATCHED';
    if busy>=2 or (busy>0 and node.effect='WRITE') then return false; end if;
    update run_checkpoint set reserved=reserved+node.ceiling where tenant=t and run_id=r;
    update tool_operation set epoch=e,state='DISPATCHED',dispatched=clock_timestamp() where tenant=t and operation_id=op;
    return true;
end $$;

-- 领域事务必须先通过此检查，并持锁至业务变更及回执一并提交。失败时只能查单或人工接管。
create function admit_step(t text,r uuid,op uuid,worker uuid,e bigint,h text,token_id uuid)
returns boolean language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare cp run_checkpoint;
begin
    select * into strict cp from run_checkpoint where tenant=t and run_id=r for update;
    return exists(select from tool_operation o where o.tenant=t and o.run_id=r and o.operation_id=op
      and o.binding=h and o.epoch=e and o.state='DISPATCHED' and o.authority=cp.authority
      and cp.registration=operation_definition(t,r) and cp.enabled and cp.owner_ref=worker and cp.epoch=e and cp.lease_until>clock_timestamp()
      and cp.deadline>clock_timestamp() and o.ticket is not distinct from token_id
      and (o.effect='READ' or (o.valid_until>clock_timestamp() and exists(
          select from intent_reservation where tenant=t and operation_id=op)))
      and not exists(select from tool_receipt where tenant=t and operation_id=op));
end $$;

-- 结算原操作不要求新派发资格。未知时保留原预留；相同终态不重复记账。
create function lookup_step(t text,r uuid,op uuid) returns text language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare node tool_operation; receipt tool_receipt;
begin
    perform 1 from run_checkpoint where tenant=t and run_id=r for update;
    select * into strict node from tool_operation where tenant=t and run_id=r and operation_id=op for update;
    if node.state not in ('DISPATCHED','UNKNOWN') then return node.state; end if;
    select * into receipt from tool_receipt where tenant=t and operation_id=op;
    if not found then
        update tool_operation set state='UNKNOWN' where tenant=t and operation_id=op;
        return 'UNKNOWN';
    end if;
    if receipt.binding<>node.binding or receipt.nano>node.ceiling
        or receipt.writes<>(case when node.effect='WRITE' and receipt.state='SUCCEEDED' then 1 else 0 end)
        then raise exception 'RECEIPT_CONFLICT'; end if;
    update run_checkpoint set reserved=reserved-node.ceiling,spent=spent+receipt.nano where tenant=t and run_id=r;
    update tool_operation set state=receipt.state where tenant=t and operation_id=op;
    return receipt.state;
end $$;
revoke all on function claim_run(text,uuid,uuid,text),confirm_write(text,uuid,uuid,text,text,uuid,timestamptz),
    dispatch_step(text,uuid,uuid,uuid,bigint,text,uuid),admit_step(text,uuid,uuid,uuid,bigint,text,uuid),
    lookup_step(text,uuid,uuid) from public;
comment on table run_checkpoint is '业务运行检查点和同事务费用预留';
comment on column run_checkpoint.tenant is '所属租户';
comment on column run_checkpoint.run_id is '运行号';
comment on column run_checkpoint.task_id is '业务任务号';
comment on column run_checkpoint.subject_ref is '授权主体';
comment on column run_checkpoint.plan_digest is '已核计划摘要';
comment on column run_checkpoint.plan_revision is '计划修订';
comment on column run_checkpoint.authority is '授权修订';
comment on column run_checkpoint.enabled is '是否允许新派发';
comment on column run_checkpoint.deadline is '绝对截止';
comment on column run_checkpoint.epoch is '执行代际';
comment on column run_checkpoint.owner_ref is '执行者引用';
comment on column run_checkpoint.lease_until is '租约到期';
comment on column run_checkpoint.cap is '总预算纳美元';
comment on column run_checkpoint.reserved is '未决预留纳美元';
comment on column run_checkpoint.spent is '已核销纳美元';
comment on table tool_operation is '受限工具操作和一次确认';
comment on column tool_operation.tenant is '所属租户';
comment on column tool_operation.run_id is '运行号';
comment on column tool_operation.operation_id is '独立操作号';
comment on column tool_operation.step is '拓扑序号';
comment on column tool_operation.requires is '前置步骤序号';
comment on column tool_operation.tool is '允许的工具';
comment on column tool_operation.tool_version is '冻结工具版本';
comment on column tool_operation.effect is '读写类型';
comment on column tool_operation.binding is '规范参数和权限证据摘要';
comment on column tool_operation.authority is '原授权修订';
comment on column tool_operation.ceiling is '最大费用纳美元';
comment on column tool_operation.state is '操作状态';
comment on column tool_operation.ticket is '单次确认号';
comment on column tool_operation.valid_until is '确认到期';
comment on column tool_operation.epoch is '派发代际';
comment on column tool_operation.dispatched is '派发准备时间';
comment on table intent_reservation is '跨运行唯一业务意图';
comment on column intent_reservation.tenant is '所属租户';
comment on column intent_reservation.object_ref is '领域对象';
comment on column intent_reservation.action_code is '业务动作';
comment on column intent_reservation.business_seq is '业务方分配序号';
comment on column intent_reservation.operation_id is '原操作号';
comment on table tool_receipt is '领域同事务最终结果';
comment on column tool_receipt.tenant is '所属租户';
comment on column tool_receipt.operation_id is '原操作号';
comment on column tool_receipt.binding is '原参数摘要';
comment on column tool_receipt.domain_version is '领域版本';
comment on column tool_receipt.result_ref is '独立回执编号';
comment on column tool_receipt.state is '领域终态';
comment on column tool_receipt.writes is '业务写入次数';
comment on column tool_receipt.nano is '实际费用纳美元';

-- 同一任务只能有一个未关闭计划。未知和已派发操作必须先查证，不能借换运行号释放预留。
create unique index active_task_plan on run_checkpoint(tenant,task_id) where enabled;
create function check_replan() returns trigger language plpgsql as $$
declare prior run_checkpoint;
begin
    if new.plan_revision=2 then
        select * into strict prior from run_checkpoint where tenant=new.tenant and task_id=new.task_id and plan_revision=1 for update;
        if prior.enabled or prior.reserved<>0 or new.plan_digest=prior.plan_digest or new.subject_ref<>prior.subject_ref
            or new.deadline>prior.deadline or new.cap>prior.cap-prior.spent or exists(
                select from tool_operation where tenant=new.tenant and run_id=prior.run_id and state in ('DISPATCHED','UNKNOWN'))
            then raise exception 'REPLAN_BLOCKED'; end if;
    end if;
    return new;
end $$;
create trigger safe_replan before insert on run_checkpoint for each row execute function check_replan();

create view operation_followup as
select o.tenant,o.run_id,o.operation_id,
    case when cp.deadline<=clock_timestamp() then 'WAIT_HUMAN'
         when o.dispatched<=clock_timestamp()-interval '5 minutes' then 'ALERT'
         else 'LOOKUP_ONLY' end as action
from tool_operation o join run_checkpoint cp using(tenant,run_id) where o.state in ('DISPATCHED','UNKNOWN');
comment on view operation_followup is '按原号查证，五分钟预警，业务期限到达转人工';
