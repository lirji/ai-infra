-- 费用均为纳美元。只有受限执行服务可登记预留，结账身份独立，客户端没有写入入口。
create table execution_budget (
    project integer not null references project(id),
    tenant_ref varchar(128) not null,
    kind text not null check(kind in ('PROJECT','TASK','TRIAL')),
    ref uuid not null,
    cap bigint not null check(cap>0),
    pending numeric(30,0) not null default 0 check(pending>=0),
    spent numeric(30,0) not null default 0 check(spent>=0),
    stopped boolean not null default false,
    expires_at timestamptz not null,
    primary key(project,tenant_ref,kind,ref),
    check((kind='PROJECT')=(ref='00000000-0000-0000-0000-000000000000'::uuid))
);
comment on table execution_budget is '付费作业三级预算，项目使用零 UUID';
comment on column execution_budget.project is '项目号';
comment on column execution_budget.tenant_ref is '租户范围';
comment on column execution_budget.kind is '项目、工单或试验';
comment on column execution_budget.ref is '受控对象编号';
comment on column execution_budget.cap is '授权上界，纳美元';
comment on column execution_budget.pending is '尚未核销的预留';
comment on column execution_budget.spent is '已核销实际消耗';
comment on column execution_budget.stopped is '人工停止或超额冻结';
comment on column execution_budget.expires_at is '不可再新增预留的时刻';

create table execution_hold (
    project integer not null,
    tenant_ref varchar(128) not null,
    intent uuid not null,
    attempt integer not null check(attempt>0),
    task_id uuid not null,
    trial uuid not null,
    request_digest text not null check(request_digest ~ '^[0-9a-f]{64}$'),
    ceiling bigint not null check(ceiling>0),
    reserved_at timestamptz not null default clock_timestamp(),
    receipt uuid unique,
    actual bigint check(actual>=0),
    settled_at timestamptz,
    primary key(project,tenant_ref,intent,attempt),
    foreign key(project,task_id) references task_identity(project,id),
    check((receipt is null)=(actual is null) and (receipt is null)=(settled_at is null))
);
comment on table execution_hold is '逐意图和尝试的费用凭证，未查明时永久占用额度';
comment on column execution_hold.project is '项目号';
comment on column execution_hold.tenant_ref is '原始租户';
comment on column execution_hold.intent is '业务意图';
comment on column execution_hold.attempt is '单调尝试序号';
comment on column execution_hold.task_id is '平台任务';
comment on column execution_hold.trial is '冻结试验';
comment on column execution_hold.request_digest is '规范请求摘要';
comment on column execution_hold.ceiling is '本次最高费用，纳美元';
comment on column execution_hold.reserved_at is '预留时刻';
comment on column execution_hold.receipt is '独立账务回执';
comment on column execution_hold.actual is '确认实付，未知保留空值';
comment on column execution_hold.settled_at is '核销时刻';

create function reserve_execution(p integer, tenant_id text, task uuid, experiment uuid, operation uuid,
                                  seq_no integer, fingerprint text, amount bigint)
returns text language plpgsql security invoker set search_path=pg_catalog,public as $$
declare prev execution_hold; affected integer;
begin
    perform id from project where id=p and tenant=tenant_id for no key update;
    if not found or not exists(select 1 from visible_task_identity where project=p and id=task and tenant_ref=tenant_id)
      then raise exception 'EXECUTION_SCOPE'; end if;
    select * into prev from execution_hold where project=p and tenant_ref=tenant_id and intent=operation
      order by attempt desc limit 1;
    if found then
        if (prev.task_id,prev.trial,prev.request_digest) is distinct from (task,experiment,fingerprint)
          then raise exception 'EXECUTION_CONFLICT'; end if;
        if prev.attempt=seq_no and prev.ceiling=amount then
            return case when prev.actual is null then 'CHECK_REQUIRED' else 'SETTLED' end;
        end if;
        if prev.actual is null or seq_no!=prev.attempt+1 then raise exception 'EXECUTION_CONFLICT'; end if;
    elsif seq_no!=1 then raise exception 'EXECUTION_SEQUENCE';
    end if;
    -- 任意一层缺失、过期、停止或越额，异常使已更新的层一起回滚。
    update execution_budget set pending=pending+amount
      where project=p and tenant_ref=tenant_id and not stopped and expires_at>clock_timestamp()
      and spent+pending+amount<=cap
      and (kind='PROJECT' or (kind='TASK' and ref=task) or (kind='TRIAL' and ref=experiment));
    get diagnostics affected=row_count;
    if affected!=3 then raise exception 'EXECUTION_LIMIT'; end if;
    insert into execution_hold(project,tenant_ref,intent,attempt,task_id,trial,request_digest,ceiling)
        values(p,tenant_id,operation,seq_no,task,experiment,fingerprint,amount);
    insert into event_outbox(project,topic,reference) values(p,'EXECUTION_RESERVED',operation::text||':'||seq_no);
    return 'RESERVED';
end;
$$;

create function settle_execution(p integer, tenant_id text, operation uuid, seq_no integer, evidence uuid, cost bigint)
returns text language plpgsql security invoker set search_path=pg_catalog,public as $$
declare h execution_hold; affected integer; outcome text;
begin
    -- 撤权、转租或超期后仍要核销原账。只允许对原租户、原意图和原尝试结账。
    perform id from project where id=p for no key update;
    select * into strict h from execution_hold where project=p and tenant_ref=tenant_id
        and intent=operation and attempt=seq_no for update;
    if cost is null or cost<0 or evidence is null then raise exception 'INVALID_RECEIPT'; end if;
    outcome=case when cost>h.ceiling then 'OVERRUN' else 'SETTLED' end;
    if h.receipt is not null then
        if h.receipt=evidence and h.actual=cost then return outcome; end if;
        raise exception 'RECEIPT_CONFLICT';
    end if;
    update execution_budget set pending=pending-h.ceiling,spent=spent+cost,stopped=stopped or cost>h.ceiling
      where project=p and tenant_ref=tenant_id and
        (kind='PROJECT' or (kind='TASK' and ref=h.task_id) or (kind='TRIAL' and ref=h.trial));
    get diagnostics affected=row_count;
    if affected!=3 then raise exception 'EXECUTION_LEDGER'; end if;
    update execution_hold set actual=cost,receipt=evidence,settled_at=clock_timestamp()
      where project=p and tenant_ref=tenant_id and intent=operation and attempt=seq_no;
    insert into event_outbox(project,topic,reference) values(p,'EXECUTION_'||outcome,operation::text||':'||seq_no);
    return outcome;
end;
$$;
revoke execute on function reserve_execution(integer,text,uuid,uuid,uuid,integer,text,bigint) from public;
revoke execute on function settle_execution(integer,text,uuid,integer,uuid,bigint) from public;
comment on function reserve_execution(integer,text,uuid,uuid,uuid,integer,text,bigint) is '逐尝试原子预留，重复请求不得再次出站';
comment on function settle_execution(integer,text,uuid,integer,uuid,bigint) is '用独立回执核销预留，超过上界冻结三层额度';
