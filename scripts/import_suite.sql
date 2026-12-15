begin;
create temp table incoming (body jsonb) on commit drop;
copy incoming from stdin;
-- payload
\.
insert into suite_run(id,project,digest,dataset,reports,pairs)
select (body->>'id')::uuid,1,body->>'digest',body->'dataset',body->'reports',body->'pairs' from incoming
on conflict(id) do nothing;
do $$
begin
 if not exists(select 1 from incoming i join suite_run s on s.id=(i.body->>'id')::uuid
   where s.project=1 and s.digest=i.body->>'digest' and s.dataset=i.body->'dataset'
   and s.reports=i.body->'reports' and s.pairs=i.body->'pairs') then
   raise exception '同一批次内容不一致，取消导入';
 end if;
 if (select sum(priced) from suite_summary where id=(select (body->>'id')::uuid from incoming)) is distinct from 240::numeric then
 raise exception '真实计量缺失，取消导入';
 end if;
end $$;
commit;
