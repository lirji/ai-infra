begin;
create temp table raw on commit drop as select convert_from(decode('-- load','hex'),'utf8')::jsonb body;
insert into embedding_day
select project,billed,'text-embedding-3-small',tokens,unresolved from raw,
jsonb_to_recordset(body->'vectors') s(project int,billed date,tokens bigint,unresolved bigint)
on conflict(project,billed,model) do update set tokens=excluded.tokens,unresolved=excluded.unresolved
 where (embedding_day.tokens,embedding_day.unresolved) is distinct from (excluded.tokens,excluded.unresolved);
create temp table incoming on commit drop as
select project,day billed,model,kind,usd,body->>'source' digest from raw,
 jsonb_to_recordset(body->'rows') s(project int,day date,model text,kind text,usd numeric);
insert into invoice_line(project,billed,model,kind,usd,digest) select * from incoming on conflict do nothing;
do $$
begin
 if exists(select 1 from incoming a join invoice_line b using(project,billed,model,kind) where a.usd<>b.usd)
 then raise exception '已有不同金额，拒绝自动覆盖'; end if;
end $$;
select json_build_object('lines',coalesce((select json_agg(t) from billing_compare t),'[]'),
 'periods',coalesce((select json_agg(v order by period desc,project,span) from billing_period v),'[]'));
commit;
