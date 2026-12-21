-- 费用日报只用于读取。原账本、审批、预留和预算判定不依赖投影。
create table ledger_day (
    project int not null references project(id) on delete cascade,
    billed date not null,
    refreshed timestamptz,
    primary key(project,billed)
);
comment on table ledger_day is 'UTC 日投影的领取单元，空日期映射为负无穷';
comment on column ledger_day.project is '项目编号';
comment on column ledger_day.billed is '请求授予日，无预留时为接收日';
comment on column ledger_day.refreshed is '最后一次重建时刻，空表示需要回源';

create table ledger_dirty (
    project int not null references project(id) on delete cascade,
    billed date not null,
    bucket smallint not null check(bucket between 0 and 15),
    generation uuid not null default gen_random_uuid(),
    primary key(project,billed,bucket)
);
comment on table ledger_dirty is '费用日投影的失效桶，批量写入按项目日期和桶合并';
comment on column ledger_dirty.project is '项目编号';
comment on column ledger_dirty.billed is '受变更影响的 UTC 日期';
comment on column ledger_dirty.bucket is '请求或账单模型对应的散列桶';
comment on column ledger_dirty.generation is '重建时只允许清除读取过的版本';

-- 只保留每组统计和必须逐笔核对的未决请求。已结算明细不重复存储。
create table ledger_projection (
    project int not null,
    billed date not null,
    model text not null,
    key_id uuid,
    client_tag text,
    calls bigint,
    succeeded bigint,
    amount numeric,
    pending numeric,
    unresolved bigint,
    id uuid,
    started timestamptz,
    outcome text,
    foreign key(project,billed) references ledger_day on delete cascade,
    check ((id is null)=(calls is not null))
);
comment on table ledger_projection is '按模型、密钥、用户标签的费用合计与未核实条目，可从账本完整重建';
comment on column ledger_projection.project is '项目编号';
comment on column ledger_projection.billed is 'UTC 计费日';
comment on column ledger_projection.model is '模型名称，缺失时使用原有 unknown';
comment on column ledger_projection.key_id is '分摊密钥编号，不含口令';
comment on column ledger_projection.client_tag is '客户端已脱敏的用户标签';
comment on column ledger_projection.calls is '组内调用总数，仅汇总行';
comment on column ledger_projection.succeeded is '组内成功数量，仅汇总行';
comment on column ledger_projection.amount is '已核实的费用美元合计，无已知金额时为空';
comment on column ledger_projection.pending is '未决费用保留金额，按组或按单笔';
comment on column ledger_projection.unresolved is '尚未核实的请求数量，仅汇总行';
comment on column ledger_projection.id is '未决请求编号，汇总行为空';
comment on column ledger_projection.started is '待核请求授予时刻，无预留时为接收时刻';
comment on column ledger_projection.outcome is '待核请求终态';
create index ledger_projection_range on ledger_projection(project,billed,model);
create unique index ledger_projection_pending on ledger_projection(project,billed,id) where id is not null;
create index ledger_decision_label on decision_log(project,id) include(client_tag) where client_tag is not null;
create index review_recent on charge_review(project,approved desc,id);

create view ledger_state as
select s.project,s.billed,s.refreshed,
    s.refreshed is not null and not exists(
      select from ledger_dirty d where d.project=s.project and d.billed=s.billed) ready
from ledger_day s;
comment on view ledger_state is '同一读取快照内选择已完成投影或实时重算';

-- 非空预留优先。按索引时间范围分别扫描预留和无预留回执，避免先对整个历史做全外连接。
create function calculate_ledger(p int,d date,cutoff timestamptz default null)
returns setof ledger_projection language sql stable rows 16 as $$
    with source as (
        select r.id,coalesce(u.model,'unknown') model,coalesce(u.key_id,r.owner_key) key_id,r.started,
            u.estimated_usd,case when u.estimated_usd is null then r.held_usd end pending,
            coalesce(u.outcome,'UNRESOLVED') outcome
        from reservation r left join effective_usage u on u.project=p and u.id=r.id
        where r.project=p and d<>'-infinity' and r.started>=d::timestamp at time zone 'UTC'
          and r.started<(d+1)::timestamp at time zone 'UTC'
          and (u.provider='openai' or r.held_usd is not null)
        union all
        select u.id,u.model,u.key_id,u.created,u.estimated_usd,null,u.outcome
        from (
            select id,model,key_id,created,estimated_usd,outcome from effective_usage
            where project=p and provider='openai' and d<>'-infinity'
              and created>=d::timestamp at time zone 'UTC' and created<(d+1)::timestamp at time zone 'UTC'
            union all
            select id,model,key_id,created,estimated_usd,outcome from effective_usage
            where project=p and provider='openai' and d='-infinity' and created is null
        ) u where not exists(select from reservation r where r.project=p and r.id=u.id)
    ), lines as materialized (
        select s.id,s.model,s.key_id,t.client_tag,s.started,s.estimated_usd,s.pending,s.outcome
        from source s left join decision_log t on t.project=p and t.id=s.id and t.client_tag is not null
        where cutoff is null or s.started>=cutoff
    )
    select p,d,model,key_id,client_tag,count(*),count(*) filter(where outcome='SUCCEEDED'),
           sum(estimated_usd),sum(pending),count(*) filter(where estimated_usd is null),
           null::uuid,null::timestamptz,null::text
    from lines group by model,key_id,client_tag
    union all
    select p,d,model,null,null,null,null,null,pending,null,id,started,outcome
    from lines where estimated_usd is null
$$;

create function ledger_rows(p int,lo date default '-infinity',hi date default 'infinity')
returns setof ledger_projection language sql stable as $$
    with days as materialized (
        select billed,ready from ledger_state where project=p and billed>=lo and billed<hi
    )
    select c.* from days d join ledger_projection c using(billed)
    where d.ready and c.project=p and c.billed>=lo and c.billed<hi
    union all
    select c.* from (select billed from days where not ready) d
    cross join lateral calculate_ledger(p,d.billed) c
$$;

-- 新日期仅插入一次。已存在的日期跳过唯一索引写入，刷新不会挡住同日不同桶。
create function ensure_ledger_days() returns trigger language plpgsql as $$
begin
    insert into ledger_day(project,billed)
    select x.project,x.billed from (select distinct project,billed from added) x
    where not exists(select from ledger_day d where (d.project,d.billed)=(x.project,x.billed))
    order by 1,2 on conflict do nothing;
    return null;
end $$;
create trigger ledger_day_init after insert on ledger_dirty referencing new table as added
    for each statement execute function ensure_ledger_days();

create function utc_billing_day(t timestamptz) returns date language sql immutable as $$
    select coalesce((t at time zone 'UTC')::date,'-infinity')
$$;

-- 变更前后的日期均失效。跨午夜回执同时影响用量接收日与预留授予日。
create function mark_ledger() returns trigger language plpgsql as $$
begin
    -- 预留、用量和标签可在不同事务并发抵达。先按固定顺序领取同号分片，再用下一条语句
    -- 的已提交快照查关联日，否则跨午夜的两个写入都可能只看见自己。批量补录最多用 2048 把锁。
    if tg_table_name in ('usage_record','reservation','charge_review') then
        perform pg_advisory_xact_lock(7610,k) from (
            select distinct hashtext(id::text)&2047 k from changed order by 1
        ) locks;
    elsif tg_table_name='decision_log' then
        perform pg_advisory_xact_lock(7610,k) from (
            select distinct hashtext(id::text)&2047 k from changed where client_tag is not null order by 1
        ) locks;
    end if;
    if tg_table_name='usage_record' then
        insert into ledger_dirty(project,billed,bucket)
        select distinct c.project,k.day,get_byte(uuid_send(c.id),15)%16
        from changed c left join reservation r using(project,id)
        cross join lateral (values(utc_billing_day(c.created)),(utc_billing_day(coalesce(r.started,c.created)))) k(day)
        order by 1,2,3 on conflict(project,billed,bucket) do update set generation=excluded.generation;
    elsif tg_table_name='reservation' then
        insert into ledger_dirty(project,billed,bucket)
        select distinct c.project,k.day,get_byte(uuid_send(c.id),15)%16
        from changed c left join usage_record u using(project,id)
        cross join lateral (values(utc_billing_day(c.started)),
            (case when u.id is not null then utc_billing_day(u.created) else utc_billing_day(c.started) end)) k(day)
        order by 1,2,3 on conflict(project,billed,bucket) do update set generation=excluded.generation;
    elsif tg_table_name='charge_review' then
        insert into ledger_dirty(project,billed,bucket)
        select distinct c.project,k.day,get_byte(uuid_send(c.id),15)%16
        from changed c left join usage_record u using(project,id) left join reservation r using(project,id)
        cross join lateral (values(utc_billing_day(c.approved)),(utc_billing_day(u.created)),
            (utc_billing_day(coalesce(r.started,u.created)))) k(day)
        order by 1,2,3 on conflict(project,billed,bucket) do update set generation=excluded.generation;
    elsif tg_table_name='decision_log' then
        insert into ledger_dirty(project,billed,bucket)
        select distinct c.project,utc_billing_day(coalesce(r.started,u.created)),get_byte(uuid_send(c.id),15)%16
        from changed c left join usage_record u using(project,id) left join reservation r using(project,id)
        where c.client_tag is not null and (r.id is not null or u.id is not null)
        order by 1,2,3 on conflict(project,billed,bucket) do update set generation=excluded.generation;
    else
        insert into ledger_dirty(project,billed,bucket)
        select distinct project,billed,hashtext(model)&15 from changed
        order by 1,2,3 on conflict(project,billed,bucket) do update set generation=excluded.generation;
    end if;
    return null;
end $$;

create function reset_ledger() returns trigger language plpgsql as $$
begin
    update ledger_day set refreshed=null;
    return null;
end $$;
do $$
declare t text;
begin
    foreach t in array array['reservation','usage_record','decision_log','charge_review','invoice_line','embedding_day'] loop
        execute format('create trigger ledger_insert after insert on %I referencing new table as changed
            for each statement execute function mark_ledger()',t);
        execute format('create trigger ledger_delete after delete on %I referencing old table as changed
            for each statement execute function mark_ledger()',t);
        execute format('create trigger ledger_before_edit after update on %I referencing old table as changed
            for each statement execute function mark_ledger()',t);
        execute format('create trigger ledger_after_edit after update on %I referencing new table as changed
            for each statement execute function mark_ledger()',t);
        execute format('create trigger ledger_reset after truncate on %I for each statement execute function reset_ledger()',t);
    end loop;
end $$;
create trigger ledger_reset after insert or update or delete or truncate on openai_text_rate
    for each statement execute function reset_ledger();
create trigger ledger_reset after update or delete on deployment for each statement execute function reset_ledger();
create trigger ledger_reset after update or delete on route_revision for each statement execute function reset_ledger();

-- 初次上线只登记日期，定时任务再按固定批量填充，不在迁移事务内重算账本。
insert into ledger_day(project,billed)
select project,billed from usage_day_store
union select project,utc_billing_day(started) from reservation
union select project,utc_billing_day(approved) from charge_review
union select project,billed from invoice_line
union select project,billed from embedding_day
on conflict do nothing;

-- 先记住版本，再计算。删除标记时跳过正在被其他事务更新的桶；本事务失败则整批回滚。
create function refresh_ledger_days() returns bigint language plpgsql as $$
declare target record; pending uuid[]; n bigint:=0;
begin
    for target in
        select s.project,s.billed from ledger_day s
        where s.refreshed is null or exists(select from ledger_dirty d where d.project=s.project and d.billed=s.billed)
        order by refreshed nulls first,billed desc,project limit 8 for no key update skip locked
    loop
        select array_agg(generation) into pending from ledger_dirty
        where project=target.project and billed=target.billed;
        delete from ledger_projection where project=target.project and billed=target.billed;
        insert into ledger_projection select * from calculate_ledger(target.project,target.billed);
        update ledger_day set refreshed=clock_timestamp() where project=target.project and billed=target.billed;
        delete from ledger_dirty where ctid in (
            select ctid from ledger_dirty where project=target.project and billed=target.billed
            and generation=any(pending) order by bucket for update skip locked
        );
        n:=n+1;
    end loop;
    return n;
end $$;
