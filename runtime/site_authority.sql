-- 单一 PostgreSQL 写权实验。只能保护同库、同事务内执行且挂载触发器的写入。
begin;
create schema site_guard;
revoke all on schema site_guard from public;
set local search_path=site_guard,pg_catalog;

create table authority (
    partition_ref text primary key,
    writer name not null,
    epoch bigint not null check(epoch>0),
    phase text not null check(phase in ('ACTIVE','DRAIN','FENCED','RESTORED','VERIFIED')),
    next_writer name,
    check(next_writer is null or next_writer<>writer)
);
comment on table authority is '每个业务分区唯一写权，非活动阶段只允许独立查证';
comment on column authority.partition_ref is '授权分区';
comment on column authority.writer is '当前数据库登录';
comment on column authority.epoch is '不可倒退的主写代际';
comment on column authority.phase is '切换阶段';
comment on column authority.next_writer is '冻结目标登录';

create table stage_receipt (
    partition_ref text references authority,
    epoch bigint not null,
    phase text not null,
    target name not null,
    evidence uuid not null unique,
    operator name not null,
    primary key(partition_ref,epoch,phase)
);
comment on table stage_receipt is '独立保管的切换凭据引用';
comment on column stage_receipt.partition_ref is '授权分区';
comment on column stage_receipt.epoch is '切换前代际';
comment on column stage_receipt.phase is '申请进入的阶段';
comment on column stage_receipt.target is '切换目标';
comment on column stage_receipt.evidence is '独立证据登记号';
comment on column stage_receipt.operator is '执行登录';

-- 编排方只获得本函数执行权。证据由独立保管人预先签发，不接受调用方自报完成。
create table clearance (
    evidence uuid primary key,
    partition_ref text references authority not null,
    epoch bigint not null,
    phase text not null,
    target name not null,
    valid_until timestamptz not null,
    issuer name not null default session_user
);
comment on table clearance is '独立核实隔离、未决、恢复和审批后签发的短时凭据';
comment on column clearance.evidence is '一次性证据号';
comment on column clearance.partition_ref is '授权分区';
comment on column clearance.epoch is '切换前代际';
comment on column clearance.phase is '批准进入的阶段';
comment on column clearance.target is '批准接管的登录';
comment on column clearance.valid_until is '凭据到期时刻';
comment on column clearance.issuer is '独立核实登录';

create function advance(receipt uuid) returns bigint language plpgsql security definer
set search_path=pg_catalog,site_guard as $$
declare c clearance; a authority; expected text;
begin
    select * into strict c from clearance where evidence=receipt for share;
    select * into strict a from authority where partition_ref=c.partition_ref for update;
    expected:=case a.phase when 'ACTIVE' then 'DRAIN' when 'DRAIN' then 'FENCED'
        when 'FENCED' then 'RESTORED' when 'RESTORED' then 'VERIFIED' else 'ACTIVE' end;
    if c.epoch<>a.epoch or c.phase<>expected or c.valid_until<=clock_timestamp()
       or c.target=a.writer or (a.phase<>'ACTIVE' and c.target is distinct from a.next_writer)
       or session_user in (c.issuer,a.writer,c.target) or c.issuer in (a.writer,c.target)
    then raise exception 'STALE_OR_UNAPPROVED'; end if;
    insert into stage_receipt values(a.partition_ref,a.epoch,c.phase,c.target,receipt,session_user);
    update authority set phase=c.phase,
        next_writer=case when c.phase='ACTIVE' then null else c.target end,
        writer=case when c.phase='ACTIVE' then c.target else a.writer end,
        epoch=a.epoch+case when c.phase='ACTIVE' then 1 else 0 end
     where partition_ref=a.partition_ref returning epoch into a.epoch;
    return a.epoch;
end $$;

-- 写入方每个事务显式携带签发时的代际，不能在旧作业复活时重取。行锁与切换互斥。
create function fence() returns trigger language plpgsql security definer
set search_path=pg_catalog,site_guard as $$
declare p text; expected bigint;
begin
    if tg_op='UPDATE' and new.partition_ref is distinct from old.partition_ref then
        raise exception 'PARTITION_CHANGE';
    end if;
    p:=case when tg_op='DELETE' then old.partition_ref else new.partition_ref end;
    expected:=nullif(current_setting('nexus.writer_epoch',true),'')::bigint;
    perform from authority where partition_ref=p and phase='ACTIVE' and writer=session_user
      and epoch=expected for share;
    if not found then raise exception 'WRITER_FENCED'; end if;
    if tg_op='DELETE' then return old; end if;
    return new;
end $$;
revoke all on all functions in schema site_guard from public;
commit;
