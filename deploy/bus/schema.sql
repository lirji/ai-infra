-- 独立可选模块，仅在启用 JetStream 时安装。保留原事件历史作为审计事实。
begin;
set local lock_timeout='3s';
create schema if not exists nexus_bus;
create table if not exists nexus_bus.delivery(
 project integer not null, seq bigint not null, topic text not null,
 queued timestamptz not null default clock_timestamp(),
 attempts integer not null default 0,
 retry_after timestamptz not null default clock_timestamp(),
 consumed timestamptz, primary key(project,seq));
comment on table nexus_bus.delivery is 'JetStream 运营事件投递与幂等收件记录，不参与账单结算';
comment on column nexus_bus.delivery.project is '项目隔离编号';
comment on column nexus_bus.delivery.seq is '原始事件流水号';
comment on column nexus_bus.delivery.topic is '运营事件类型，不包含业务正文';
comment on column nexus_bus.delivery.queued is '本次投递入队时间';
comment on column nexus_bus.delivery.attempts is '领取次数，包括未确认的重试';
comment on column nexus_bus.delivery.retry_after is '未收到消费回执时的再次领取时间';
comment on column nexus_bus.delivery.consumed is '持久消费者首次确认时间';
create index if not exists delivery_ready on nexus_bus.delivery(retry_after,seq) where consumed is null;
create index if not exists delivery_age on nexus_bus.delivery(queued) where consumed is null;
create or replace function nexus_bus.enqueue() returns trigger language plpgsql as $$
begin
 insert into nexus_bus.delivery(project,seq,topic) values(new.project,new.seq,new.topic) on conflict do nothing;
 return new;
end $$;
create or replace trigger nexus_bus_enqueue after insert on public.event_history for each row execute function nexus_bus.enqueue();
insert into nexus_bus.delivery(project,seq,topic)
 select project,seq,topic from public.event_history on conflict do nothing;
grant usage on schema nexus_bus to nexus_bridge;
grant select,update(attempts,retry_after,consumed) on nexus_bus.delivery to nexus_bridge;
commit;
