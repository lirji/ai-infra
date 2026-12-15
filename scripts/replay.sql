begin read only;
with last_run as (
 select report,project from quality_job where project=1 and state in ('passed','blocked')
 and report ? 'mini' order by id desc limit 1)
select jsonb_build_object('scores',e.scores,'gap',p.gap,'total',q.report->'total',
 'rows',(select jsonb_agg(jsonb_build_object('question',x->'question',
 'full',(x->'full')-'answer'-'rid','mini',(x->'mini')-'answer'-'rid') order by n)
 from jsonb_array_elements(q.report->'rows') with ordinality rows(x,n)))
from last_run q join routing_policy p using(project) join route_evidence e using(project);
commit;
