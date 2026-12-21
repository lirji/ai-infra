-- 热项目不再逐条覆写同一日汇总。旧版读取的 usage_day 仍会对任何未合并分桶返回空值。
drop trigger usage_day_change on usage_record;
drop trigger usage_day_review on charge_review;
drop function invalidate_usage_day();
alter table usage_day rename to usage_day_store;
alter table usage_day_store add column refreshed_at timestamptz not null default '-infinity';
comment on column usage_day_store.refreshed_at is '上次重算时间，未刷新和最久未刷新的日期优先';

create table usage_dirty(
    project int not null,
    billed date not null,
    bucket smallint not null check(bucket between 0 and 15),
    generation uuid not null default gen_random_uuid(),
    primary key(project,billed,bucket),
    foreign key(project,billed) references usage_day_store(project,billed) on delete cascade
);
comment on table usage_dirty is '按请求编号散列的用量失效标记，同一 SQL 的同桶变更只写一次';
comment on column usage_dirty.project is '项目编号';
comment on column usage_dirty.billed is '用量接收 UTC 日，空时间使用负无穷';
comment on column usage_dirty.bucket is '请求编号末字节低四位';
comment on column usage_dirty.generation is '该分桶最新变更，防止重算抹掉并发写入';

create view usage_day as
select s.project,s.billed,s.generation,
       case when not exists(select from usage_dirty f where f.project=s.project and f.billed=s.billed)
            then s.measures end measures
from usage_day_store s;
comment on view usage_day is '兼容历史读路径。存在分桶变更时必须实时重算';
create or replace view usage_drift as
select project,billed from usage_day
where measures is distinct from null and measures is distinct from measure_usage(project,billed);

-- 低频价格、模型及全量重置仍会使所有日期回源，表锁和领取锁遵循固定顺序。
create or replace function reset_usage_days() returns trigger language plpgsql as $$
begin
    update usage_day_store set measures=null,generation=gen_random_uuid();
    return null;
end $$;

-- 批量写入使用 PostgreSQL 过渡表。各日期第一次出现才需要创建行，之后没有日级更新锁。
create function mark_usage_changes() returns trigger language plpgsql as $$
begin
    if tg_table_name='charge_review' then
        insert into usage_dirty(project,billed,bucket)
        select distinct c.project,coalesce((u.created at time zone 'UTC')::date,'-infinity'),
               get_byte(uuid_send(c.id),15)%16
        from changes c join usage_record u using(project,id)
        order by 1,2,3
        on conflict(project,billed,bucket) do update set generation=excluded.generation;
    else
        insert into usage_day_store(project,billed)
        select k.project,k.billed
        from (select distinct project,coalesce((created at time zone 'UTC')::date,'-infinity') billed
              from changes) k
        where not exists(select from usage_day_store s where (s.project,s.billed)=(k.project,k.billed))
        order by 1,2 on conflict do nothing;

        insert into usage_dirty(project,billed,bucket)
        select distinct project,coalesce((created at time zone 'UTC')::date,'-infinity'),
               get_byte(uuid_send(id),15)%16
        from changes order by 1,2,3
        on conflict(project,billed,bucket) do update set generation=excluded.generation;
    end if;
    return null;
end $$;

-- 同时覆盖补录、删除、修改前后的项目和日期。固定表名，不拼接用户输入。
do $$
declare t text;
begin
    foreach t in array array['usage_record','charge_review'] loop
        execute format('create trigger usage_mark_insert after insert on %I referencing new table as changes
                        for each statement execute function mark_usage_changes()',t);
        execute format('create trigger usage_mark_delete after delete on %I referencing old table as changes
                        for each statement execute function mark_usage_changes()',t);
        execute format('create trigger usage_mark_update_old after update on %I referencing old table as changes
                        for each statement execute function mark_usage_changes()',t);
        execute format('create trigger usage_mark_update_new after update on %I referencing new table as changes
                        for each statement execute function mark_usage_changes()',t);
    end loop;
end $$;

-- 仅锁领取的汇总行，不阻塞分桶外键的 KEY SHARE。更新和清标记使用同一条语句的快照。
-- 正在被写入的桶跳过，版本已改变的桶也不能清理。回滚时汇总和标记一起恢复。
create or replace function refresh_usage_days() returns bigint language sql as $$
 with claimed as materialized (
    select project,billed,generation from usage_day_store s
    where measures is not distinct from null or exists(
        select from usage_dirty d where d.project=s.project and d.billed=s.billed)
    order by refreshed_at,billed,project limit 8 for no key update skip locked
 ), pending as materialized (
    select d.project,d.billed,d.bucket,d.generation from usage_dirty d join claimed using(project,billed)
 ), refreshed as (
    update usage_day_store s set measures=measure_usage(c.project,c.billed),refreshed_at=clock_timestamp(),
        generation=gen_random_uuid()
    from claimed c where (s.project,s.billed,s.generation)=(c.project,c.billed,c.generation)
    returning s.project,s.billed
 ), done as materialized (
    select d.project,d.billed,d.bucket,d.generation from pending p join refreshed using(project,billed)
    join usage_dirty d using(project,billed,bucket,generation)
    order by 1,2,3 for update of d skip locked
 ), cleared as (
    delete from usage_dirty d using done f
    where (d.project,d.billed,d.bucket,d.generation)=(f.project,f.billed,f.bucket,f.generation)
 )
 select count(*) from refreshed
$$;

-- 空时间和常规日期分别保留索引条件。批量刷新时日期来自外层行，不能依赖常量折叠。
create or replace function measure_usage(p int,d date) returns usage_measures language sql stable as $$
 select count(*),count(*) filter(where outcome='SUCCEEDED'),count(*) filter(where input_tokens is null),
 coalesce(sum(input_tokens::bigint+output_tokens),0)::bigint,sum(first_ms),count(first_ms),
 count(*) filter(where provider='openai'),count(estimated_usd),sum(estimated_usd),
 sum(cached_tokens) filter(where estimated_usd is not null),sum(input_tokens) filter(where estimated_usd is not null)

 from (
    select outcome,input_tokens,output_tokens,first_ms,provider,estimated_usd,cached_tokens
    from effective_usage where project=p and d<>'-infinity'::date
    and created>=d::timestamp at time zone 'UTC' and created<(d+1)::timestamp at time zone 'UTC'
    union all
    select outcome,input_tokens,output_tokens,first_ms,provider,estimated_usd,cached_tokens
    from effective_usage where project=p and d='-infinity'::date and created is null
 ) lines
$$;
