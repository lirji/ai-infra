-- psql -X -v project=1 -v month=2026-01 -f scripts/history.sql
-- 默认只比对。显式 -v apply=true 才创建分区和追加副本。
\set ON_ERROR_STOP on
\if :{?apply}
\else
\set apply false
\endif
begin isolation level repeatable read;
set local timezone='UTC';
set local lock_timeout='2s';
set local statement_timeout='60s';
create temporary table scope (
    p int not null check(p>0),
    m date not null check(m<date_trunc('month',now())::date and extract(day from m)=1)
) on commit drop;
insert into scope values (:'project'::int,(:'month'||'-01')::date);
select m as start_date,(m+interval '1 month')::date as end_date from scope \gset
-- 使用同一数据库快照核对费用和路由，不读取原始输入、输出、凭证和用户标识。
create temporary table history_source on commit drop as
select 'DECISION'::text kind,d.id request_id,
    jsonb_build_object('created',created,'node',node,'model',model,'category',category,'reason',reason,
      'source',source,'saved',saved,'duration',duration,'status',status,'trace',trace,'policy',policy,'prompt',prompt) detail
from decision_log d
where project=:'project'::int and created>=:'start_date'::date and created<:'end_date'::date
union all
select 'SPEND',s.id,jsonb_build_object('billed',billed,'started',started,'model',model,'outcome',outcome,
     'estimated_usd',estimated_usd,'pending',pending)
from spend_line s
where project=:'project'::int and billed>=:'start_date'::date and billed<:'end_date'::date;
alter table history_source add primary key(kind,request_id);
\if :apply
do $$
declare month_start date; part text; field text;
begin
    select m into strict month_start from scope;
    if not exists(select from history_source) then raise exception '无可归档记录'; end if;
    if exists(select from history_source where kind='SPEND' and
        (detail->>'estimated_usd' is null or detail->>'pending' is not null))
        then raise exception '存在待核费用，未归档'; end if;
    part:='history_cold_'||to_char(month_start,'YYYYMM');
    if not pg_try_advisory_xact_lock(7612,month_start-date '2000-01-01')
        then raise exception '同月归档正在执行'; end if;
    if to_regclass(part) is null then
        execute format('create table %I partition of history_cold for values from (%L) to (%L)',
            part,month_start,(month_start+interval '1 month')::date);
        execute format('comment on table %I is %L',part,'UTC 冷副本分区 '||month_start);
        for field in select attname from pg_attribute where attrelid='history_cold'::regclass and attnum>0 loop
            execute format('comment on column %I.%I is %L',part,field,
                (select col_description(attrelid,attnum) from pg_attribute where attrelid='history_cold'::regclass and attname=field));
        end loop;
    end if;
end $$;
insert into history_cold(period,project,kind,request_id,detail)
select m,p,kind,request_id,detail from scope cross join history_source on conflict do nothing;
\endif
-- 按主键逐行比较，避免只比较合计遗漏等额错配。历史差异不得覆盖。
create temporary table history_check on commit drop as
select count(*) filter(where s.request_id is not null) source_rows,
       count(*) filter(where c.request_id is not null) cold_rows,
       count(*) filter(where s.detail is distinct from c.detail) differences,
       count(*) filter(where s.kind='SPEND' and s.detail->>'estimated_usd' is null) unresolved,
       sum((s.detail->>'estimated_usd')::numeric) source_usd,
       sum((c.detail->>'estimated_usd')::numeric) cold_usd
from history_source s full join
 (select kind,request_id,detail from history_cold where period=:'start_date'::date and project=:'project'::int) c
using(kind,request_id);
table history_check;
\if :apply
do $$
begin
    if exists(select from history_check where differences<>0 or source_usd is distinct from cold_usd)
        then raise exception '历史副本不一致，整批回滚'; end if;
end $$;
\endif
commit;
