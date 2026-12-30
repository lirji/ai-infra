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

alter table stage_receipt add column entered_at timestamptz not null default clock_timestamp();
comment on column stage_receipt.entered_at is '前序阶段生效时刻，早于此刻的观测不得推进下一阶段';

-- 排空可以随时请求。排空后的各阶段必须从独立观察登录取得当期双向探测和六处拒写证据。
create table isolation_witness (
    evidence uuid primary key references clearance(evidence),
    observer name not null default session_user,
    observed_at timestamptz not null default clock_timestamp(),
    quorum boolean not null,
    forward_ok boolean not null,
    reverse_ok boolean not null,
    old_writer_blocked text[] not null,
    probe uuid not null unique
);
comment on table isolation_witness is '独立观察方出具的本阶段仲裁与写隔离回执';
comment on column isolation_witness.evidence is '单次切换许可，固定分区、目标、代际和阶段';
comment on column isolation_witness.observer is '与签发、执行和站点分离的观察登录';
comment on column isolation_witness.observed_at is '数据库接收观察时刻';
comment on column isolation_witness.quorum is '观察方确认仲裁仍有效';
comment on column isolation_witness.forward_ok is '源至目标的控制通道探测可达';
comment on column isolation_witness.reverse_ok is '目标至源的控制通道探测可达';
comment on column isolation_witness.old_writer_blocked is '原代际实测拒写的生效点';
comment on column isolation_witness.probe is '独立保管的完整探测记录编号';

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
    if c.phase<>'DRAIN' and not exists(
        select from isolation_witness w join stage_receipt prev
            on prev.partition_ref=a.partition_ref and prev.epoch=a.epoch and prev.phase=a.phase
        where w.evidence=receipt and w.observer not in (session_user,c.issuer,a.writer,c.target)
            and w.observed_at<=clock_timestamp() and w.observed_at>=prev.entered_at and w.observed_at>clock_timestamp()-interval '30 seconds'
            and w.quorum and w.forward_ok and w.reverse_ok
            and cardinality(w.old_writer_blocked)=6 and w.old_writer_blocked @> array['api','job','workflow','billing','budget','domain'])
        then raise exception 'ISOLATION_UNPROVEN'; end if;
    insert into stage_receipt(partition_ref,epoch,phase,target,evidence,operator)
        values(a.partition_ref,a.epoch,c.phase,c.target,receipt,session_user);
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
