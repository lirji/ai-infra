-- 同一个时间戳内按编号升序翻页，游标保留微秒精度。
create index usage_seek on usage_record(project,created desc,id);
create type usage_measures as (
 requests bigint,success bigint,unknown bigint,tokens bigint,first_total numeric,first_count bigint,
 openai_requests bigint,priced_requests bigint,estimated_usd numeric,cached_tokens bigint,priced_input bigint
);

-- 当前交易和后台重算复用同一金额口径。无价格与零金额保持可区分。
create function measure_usage(p int,d date) returns usage_measures language sql stable as $$
 select count(*),count(*) filter(where outcome='SUCCEEDED'),count(*) filter(where input_tokens is null),
 coalesce(sum(input_tokens::bigint+output_tokens),0)::bigint,sum(first_ms),count(first_ms),
 count(*) filter(where provider='openai'),count(estimated_usd),sum(estimated_usd),
 sum(cached_tokens) filter(where estimated_usd is not null),sum(input_tokens) filter(where estimated_usd is not null)
 from effective_usage where project=p and case when d='-infinity'::date then created is null
 else created>=d::timestamp at time zone 'UTC' and created<(d+1)::timestamp at time zone 'UTC' end
$$;

create table usage_day(
 project int not null references project(id) on delete cascade,
 billed date not null,
 generation uuid not null default gen_random_uuid(),
 measures usage_measures,
 primary key(project,billed)
);
comment on table usage_day is '工作区日汇总，可从原始用量与已核金额重建';
comment on column usage_day.project is '项目编号';
comment on column usage_day.billed is '用量接收的 UTC 日';
comment on column usage_day.generation is '失效版本，后台不得覆盖后到的变更';
comment on column usage_day.measures is '空表示本日有变更，查询实时回源';

create function invalidate_usage_day() returns trigger language plpgsql as $$
declare old_day date; new_day date;
begin
 if tg_op='UPDATE' and old is not distinct from new then return null; end if;
 if tg_table_name='charge_review' then
   if tg_op!='INSERT' then select coalesce((created at time zone 'UTC')::date,'-infinity') into old_day from usage_record where id=old.id; end if;
   if tg_op!='DELETE' then select coalesce((created at time zone 'UTC')::date,'-infinity') into new_day from usage_record where id=new.id; end if;
 else
   if tg_op!='INSERT' then old_day:=coalesce((old.created at time zone 'UTC')::date,'-infinity'); end if;
   if tg_op!='DELETE' then new_day:=coalesce((new.created at time zone 'UTC')::date,'-infinity'); end if;
 end if;
 insert into usage_day(project,billed)
 select distinct p,d from (values(old.project,old_day),(new.project,new_day)) x(p,d)
 where d is not null order by p,d
 on conflict(project,billed) do update set generation=excluded.generation,measures=null;
 return null;
end $$;
create trigger usage_day_change after insert or update or delete on usage_record
 for each row execute function invalidate_usage_day();
create trigger usage_day_review after insert or update or delete on charge_review
 for each row execute function invalidate_usage_day();
insert into usage_day(project,billed)
 select distinct project,coalesce((created at time zone 'UTC')::date,'-infinity') from usage_record;

-- 更新前再次核对版本，计算期间不持有写锁。租户之间不共享热行。
create function refresh_usage_days() returns bigint language sql as $$
 with todo as materialized (
  select project,billed,generation,measure_usage(project,billed) value
  from (select * from usage_day where measures is not distinct from null order by billed,project limit 8) q
 ), changed as (
  update usage_day d set measures=t.value from todo t
  where (d.project,d.billed,d.generation)=(t.project,t.billed,t.generation) and d.measures is not distinct from null
  returning 1
 ) select count(*) from changed
$$;

create view usage_drift as
 select project,billed from usage_day
 where measures is distinct from null and measures is distinct from measure_usage(project,billed);
comment on view usage_drift is '只读核对已发布的日汇总，未刷新分区实时回源';

-- 低频基础数据修订使已有统计回源，覆盖运维修正和批量还原。
create function reset_usage_days() returns trigger language plpgsql as $$
begin
 update usage_day set measures=null,generation=gen_random_uuid();
 return null;
end $$;
create trigger usage_rate_reset after insert or update or delete or truncate on openai_text_rate
 for each statement execute function reset_usage_days();
create trigger usage_model_reset after update or delete on deployment
 for each statement execute function reset_usage_days();
create trigger usage_revision_reset after update or delete on route_revision
 for each statement execute function reset_usage_days();
create trigger usage_data_reset after truncate on usage_record
 for each statement execute function reset_usage_days();
create trigger usage_review_reset after truncate on charge_review
 for each statement execute function reset_usage_days();
