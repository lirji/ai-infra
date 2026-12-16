-- V14 与早期时间线索引重复。仅在完整有效、无约束且定义一致时移除副本。
set local lock_timeout = '3s';
do $$
declare pair record;
begin
  for pair in select * from (values
    ('decision_log','decision_project_time','decision_by_time'),
    ('usage_record','usage_by_project','usage_by_time')) as t(rel,keep_idx,dup_idx)
  loop
    if exists (
      select 1 from pg_index a join pg_index b on a.indrelid=b.indrelid
      where a.indrelid=to_regclass('public.'||pair.rel)
        and a.indexrelid=to_regclass('public.'||pair.keep_idx)
        and b.indexrelid=to_regclass('public.'||pair.dup_idx)
        and a.indisvalid and a.indisready and not b.indisunique
        and not b.indisreplident and not b.indisclustered
        and split_part(pg_get_indexdef(a.indexrelid),' USING ',2)
          = split_part(pg_get_indexdef(b.indexrelid),' USING ',2)
    ) then
      execute format('drop index public.%I',pair.dup_idx);
    end if;
  end loop;
end $$;
