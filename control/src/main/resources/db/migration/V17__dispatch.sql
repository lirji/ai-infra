-- 只分区待领取索引，保持密文主键、全局幂等与每槽唯一约束。
create table batch_ready(
 project integer not null,id char(64) not null references batch_cipher(id) on delete cascade,
 eligible bigint not null,expires bigint not null,priority smallint not null,birth bigint not null,
 primary key(project,id)
) partition by hash(project);
comment on table batch_ready is '按项目散列的就绪队列，密文仍由批次表持有';
comment on column batch_ready.project is '调度项目';
comment on column batch_ready.id is '批次标识';
comment on column batch_ready.eligible is '最早领取时间';
comment on column batch_ready.expires is '保留时间';
comment on column batch_ready.priority is '优先级';
comment on column batch_ready.birth is '入队时间';
do $$ begin
 for i in 0..7 loop
 execute format('create table batch_ready_%s partition of batch_ready for values with(modulus 8,remainder %s)',i,i);
 end loop;
end $$;
create index ready_due on batch_ready(project,eligible,birth);
create function sync_batch_ready() returns trigger language plpgsql as $$
begin
 if tg_op='UPDATE' and old.project is not null and old.eligible is not null then
  delete from batch_ready where project=old.project and id=old.id;
 end if;
 if new.eligible is not null then
  insert into batch_ready values(new.project,new.id,new.eligible,new.expires,new.priority,new.birth);
 end if;
 return new;
end $$;
create trigger after_batch_ready after insert or update on batch_cipher for each row execute function sync_batch_ready();
insert into batch_ready select project,id,eligible,expires,priority,birth from batch_cipher where eligible is not null;
create table dead_letter(
 batch_id char(64) references batch_cipher(id) on delete cascade, item integer,attempt text,
 project integer not null,reason text not null,created timestamptz not null default now(), replayed timestamptz,
 primary key(batch_id,item,attempt)
);
comment on table dead_letter is '死信及重投记录，随批次过期清除';
comment on column dead_letter.batch_id is '加密批次唯一键';
comment on column dead_letter.item is '条目序号';
comment on column dead_letter.attempt is '失败请求编号';
comment on column dead_letter.project is '项目';
comment on column dead_letter.reason is '终态原因';
comment on column dead_letter.created is '进入死信时间';
comment on column dead_letter.replayed is '重投时间';
