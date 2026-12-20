begin read only;
set local statement_timeout='10s';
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
), charges as materialized (
 -- spend_line 内含多表定价表达式，按行计算一次供差额与全组冻结检查共用。
 select project,billed,model,estimated_usd,pending,outcome from spend_line
), pending as (
 -- 覆盖整本生成账，不受页面最近 200 行限制。只有全组均有冻结上限才列出合计。
 select project,billed,model,count(*) filter(where estimated_usd is null) requests,
        case when count(pending) filter(where estimated_usd is null)=count(*) filter(where estimated_usd is null)
             then sum(pending) filter(where estimated_usd is null) end held,
        bool_and(outcome='FAILED') filter(where estimated_usd is null) failed,
        sum(estimated_usd) estimate
 from charges group by project,billed,model having count(*)>count(estimated_usd)
), evidence as (
 -- 差额按当日同项目、模型的全部已知费用扣减，不能用冻结额填充供应商金额。
 select p.*,b.usd stored,i.usd incoming,coalesce(i.usd,b.usd)-coalesce(p.estimate,0) residual
 from pending p
 left join invoice_line b on (b.project,b.billed,b.model,b.kind)=(p.project,p.billed,p.model,'chat')
 left join incoming i on (i.project,i.billed,i.model,i.kind)=(p.project,p.billed,p.model,'chat')
), groups as (
 select project,billed as day,model,requests,held::text held_usd,
 case when incoming<>stored then 'CONFLICT'
      when billed>=(now() at time zone 'UTC')::date then 'OPEN_DAY'
      when residual is null then 'MISSING_INVOICE'
      when not failed or held is null then 'REQUEST_EVIDENCE'
      when residual not between 0 and held then 'OUT_OF_RANGE'
      when requests>200 then 'GROUP_LIMIT'
      when requests=1 then 'SINGLE_REVIEW' else 'GROUP_REVIEW' end reason
 from evidence
)
select json_build_object('new',count(*) filter(where action='NEW'),
 'unchanged',count(*) filter(where action='UNCHANGED'),
 'conflicts',count(*) filter(where action='CONFLICT'),
 'incomplete',count(*) filter(where status='INCOMPLETE'),
 'differences',count(*) filter(where status='DIFFERENCE'),
 'pending_groups',coalesce((select json_agg(g order by project,day,model) from groups g),'[]'),
 'lines',coalesce(json_agg(c order by project,billed,model,kind),'[]'))
 from checked c;
commit;
