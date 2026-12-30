-- 可选接线。退款接收库和写权权威共库时，在开放发送登录之前一次安装。
begin;
alter table refund_sink.approval add column writer_epoch bigint check(writer_epoch>0);
comment on column refund_sink.approval.writer_epoch is '审批时由接收库锁定的站点写代，安装前的审批保持空且不得续发';

-- 不能让签发人或旧作业自行选择新代。与站点切换串行。
create function refund_sink.pin_writer() returns trigger language plpgsql security definer
set search_path=pg_catalog,refund_sink,pg_temp as $$
begin
    select s.epoch into new.writer_epoch from site_guard.authority s
        join policy_rule r on r.partition_ref=s.partition_ref
        where r.id=new.rule_id and s.phase='ACTIVE' and s.writer=new.sender for share of s;
    if not found then raise exception 'WRITER_FENCED'; end if;
    return new;
end $$;
create trigger pin_writer before insert on refund_sink.approval
for each row execute function refund_sink.pin_writer();

-- 在实际接收记录所在事务复验。等待写权锁之后再核对授权截止时间。
create function refund_sink.check_writer() returns trigger language plpgsql security definer
set search_path=pg_catalog,refund_sink,pg_temp as $$
declare deadline timestamptz;
begin
    select a.expires into deadline from approval a join policy_rule r on r.id=a.rule_id
        join site_guard.authority s on s.partition_ref=r.partition_ref
        where a.delivery=new.delivery and s.phase='ACTIVE' and s.writer=session_user
          and s.epoch=a.writer_epoch and a.sender=session_user and a.revoked is null
          and r.withdrawn is null for share of s;
    if not found or deadline<=clock_timestamp() then raise exception 'WRITER_FENCED'; end if;
    new.accepted_at:=clock_timestamp();
    return new;
end $$;
create trigger check_writer before insert on refund_sink.received
for each row execute function refund_sink.check_writer();
revoke all on function refund_sink.pin_writer(),refund_sink.check_writer() from public;
commit;
