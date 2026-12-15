begin read only;
with incoming as (
 select project,day billed,model,kind,usd
 from jsonb_to_recordset(convert_from(decode('-- rows','hex'),'utf8')::jsonb)
 s(project int,day date,model text,kind text,usd numeric)
), checked as (
 select i.project,i.billed,i.model,i.kind,i.usd,
 case when b.usd is null then 'NEW' when b.usd=i.usd then 'UNCHANGED' else 'CONFLICT' end action,
 case when b.estimate is null or b.unresolved>0 then 'INCOMPLETE'
      when b.estimate=i.usd then 'MATCH' else 'DIFFERENCE' end status,
 case when b.unresolved=0 then i.usd-b.estimate end delta
 from incoming i left join billing_compare b using(project,billed,model,kind)
)
select json_build_object('new',count(*) filter(where action='NEW'),
 'unchanged',count(*) filter(where action='UNCHANGED'),
 'conflicts',count(*) filter(where action='CONFLICT'),
 'incomplete',count(*) filter(where status='INCOMPLETE'),
 'differences',count(*) filter(where status='DIFFERENCE'),
 'lines',json_agg(c order by project,billed,model,kind))
 from checked c;
commit;
