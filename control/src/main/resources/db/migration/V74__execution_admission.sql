-- 切换前形成的未决预留只能查账和结算，不能直接转成新代出站许可。
alter table execution_hold add column switch_generation bigint;
comment on column execution_hold.switch_generation is '预留时的付费开关代际，旧记录为空且不可用于新执行';

create function stamp_execution_hold() returns trigger language plpgsql security definer
set search_path=pg_catalog,public,pg_temp as $$
begin
    select generation into new.switch_generation from execution_switch where channel='PAID' and enabled for share;
    if not found then raise exception 'EXECUTION_STOPPED'; end if;
    return new;
end;
$$;
create trigger stamp_execution_hold before insert on execution_hold for each row execute function stamp_execution_hold();

-- 独立授权方按原预留登记一次性票据。工作进程只拿 EXECUTE，不能批准、续签或直接更新票据。
create table execution_permit (
    ticket uuid primary key,
    project integer not null,
    tenant_ref varchar(128) not null,
    intent uuid not null,
    attempt integer not null,
    app varchar(128) not null,
    subject_ref varchar(128) not null,
    action text not null check(action in ('EVAL_RUN','SKILL_RUN')),
    grant_revision bigint not null,
    grant_created timestamptz not null,
    worker text not null check(worker<>''),
    epoch bigint not null check(epoch>0),
    lease_until timestamptz not null check(isfinite(lease_until)),
    approved_by text not null default session_user,
    admitted_at timestamptz,
    canceled_at timestamptz,
    canceled_by text,
    unique(project,tenant_ref,intent,attempt),
    foreign key(project,tenant_ref,intent,attempt) references execution_hold(project,tenant_ref,intent,attempt),
    check(worker<>approved_by),
    check((canceled_at is null)=(canceled_by is null))
);
comment on table execution_permit is '单次执行前的委托、工作租约和查单边界，独立批准后才可消费';
comment on column execution_permit.ticket is '独立批准票号';
comment on column execution_permit.project is '原始项目';
comment on column execution_permit.tenant_ref is '原始租户';
comment on column execution_permit.intent is '已预留意图';
comment on column execution_permit.attempt is '原尝试号';
comment on column execution_permit.app is '获准应用';
comment on column execution_permit.subject_ref is '审批绑定的业务主体';
comment on column execution_permit.action is '唯一执行用途';
comment on column execution_permit.grant_revision is '审批时功能授权修订';
comment on column execution_permit.grant_created is '审批时功能授权创建时刻';
comment on column execution_permit.worker is '获准执行的独立登录身份';
comment on column execution_permit.epoch is '批准的工作代际';
comment on column execution_permit.lease_until is '工作租约与任务截止时间的较早值';
comment on column execution_permit.approved_by is '登记批准票的数据库登录身份';
comment on column execution_permit.admitted_at is '首次放行时刻，之后只能查单';
comment on column execution_permit.canceled_at is '要求停止的时间，在途费用仍待核销';
comment on column execution_permit.canceled_by is '取消操作登录身份';

create function admit_execution(approval uuid, worker_epoch bigint, fingerprint text, amount bigint)
returns text language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare a execution_permit%rowtype; h execution_hold%rowtype; gate bigint; expiration timestamptz;
        budget_expiration timestamptz; levels integer; admitted timestamptz;
begin
    -- 先锁项目再锁票据，与撤销、阻断和结算统一顺序。工作身份从数据库会话取值。
    perform 1 from project p join execution_permit e on e.project=p.id and e.tenant_ref=p.tenant
      where e.ticket=approval and e.worker=session_user for no key update of p;
    if not found then raise exception 'ADMISSION_DENIED'; end if;
    select * into strict a from execution_permit where ticket=approval and worker=session_user for update;
    select * into strict h from execution_hold where project=a.project and tenant_ref=a.tenant_ref
        and intent=a.intent and attempt=a.attempt for update;
    if (worker_epoch,fingerprint,amount) is distinct from (a.epoch,h.request_digest,h.ceiling)
        then raise exception 'ADMISSION_CONFLICT'; end if;
    if a.admitted_at is not null or h.receipt is not null then return 'CHECK_REQUIRED'; end if;
    select generation into gate from execution_switch where channel='PAID' and enabled for share;
    if gate is null or gate is distinct from h.switch_generation or a.canceled_at is not null
       or not exists(select 1 from visible_task_identity where project=a.project and tenant_ref=a.tenant_ref
           and app=a.app and id=h.task_id) then raise exception 'ADMISSION_DENIED'; end if;
    select valid_until into expiration from task_live_grant where project=a.project and tenant_ref=a.tenant_ref
      and subject_ref=a.subject_ref and app=a.app and action=a.action
      and revision=a.grant_revision and created_at=a.grant_created for share;
    if not found then raise exception 'ADMISSION_DENIED'; end if;
    select count(*),min(expires_at) into levels,budget_expiration from (
        select expires_at from execution_budget where project=a.project and tenant_ref=a.tenant_ref
          and not stopped and pending>=h.ceiling and spent+pending<=cap
          and (kind='PROJECT' or (kind='TASK' and ref=h.task_id) or (kind='TRIAL' and ref=h.trial))
          order by kind for share
    ) locked;
    -- 等锁期间可能失租，最后一次取数据库时间，未决占款不因拒绝而释放。
    admitted:=clock_timestamp();
    if levels<>3 or admitted>=least(expiration,budget_expiration,a.lease_until)
        then raise exception 'ADMISSION_DENIED'; end if;
    update execution_permit set admitted_at=admitted where ticket=approval;
    insert into event_outbox(project,topic,reference) values(a.project,'EXECUTION_ADMITTED',approval::text);
    return 'ADMITTED';
end;
$$;
revoke execute on function admit_execution(uuid,bigint,text,bigint) from public;
comment on function admit_execution(uuid,bigint,text,bigint) is '检查原委托、预算、停止和租约，仅首次允许执行，未知结果查单';

create function cancel_execution(approval uuid) returns text
language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare a execution_permit%rowtype;
begin
    select * into a from execution_permit where ticket=approval and approved_by=session_user for update;
    if not found then raise exception 'ADMISSION_DENIED'; end if;
    if a.canceled_at is null then
        update execution_permit set canceled_at=clock_timestamp(),canceled_by=session_user where ticket=approval;
        insert into event_outbox(project,topic,reference) values(a.project,'EXECUTION_CANCELED',approval::text);
    end if;
    return case when a.admitted_at is null then 'CANCELED' else 'CHECK_REQUIRED' end;
end;
$$;
revoke execute on function cancel_execution(uuid) from public;
comment on function cancel_execution(uuid) is '原批准身份要求停止，已放行的尝试仍需查账';
