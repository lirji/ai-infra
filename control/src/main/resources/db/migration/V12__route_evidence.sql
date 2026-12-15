-- 评测变更不会自动扩大流量。旧策略仍保留，但未绑定新批次时只观察。
alter table routing_policy add column approved_run uuid references suite_run(id);
comment on column routing_policy.approved_run is '本次允许参与自动换模的评测批次，空值只观察';
alter table decision_log add column evidence_run uuid references suite_run(id);
comment on column decision_log.evidence_run is '推荐时使用的可核验评测批次，未使用时为空';
create index suite_latest on suite_run(project,created desc,id desc);

create view route_evidence as
with expected(category,n) as (
 values ('日常问答',200),('数学逻辑',200),('Java',200),('SQL',150),('分布式',150),
        ('摘要',100),('信息提取',100),('多轮',100)
), latest as (
 select distinct on (project) project,id,digest from suite_run order by project,created desc,id desc
), paired as (
 select r.project,r.id,e.category,
   count(s.model)=2 and bool_and(s.total=e.n and s.invalid=0 and s.packs=s.priced
       and s.packs*10=e.n and s.correct between 0 and s.total) ok,
   100*(max(s.correct::numeric/nullif(s.total,0)) filter(where s.model='gpt-4.1')
      -max(s.correct::numeric/nullif(s.total,0)) filter(where s.model='gpt-4.1-mini')) delta
 from latest r cross join expected e
 left join suite_summary s on s.id=r.id and s.category=e.category and s.model in ('gpt-4.1','gpt-4.1-mini')
 where r.digest='76bee1d96e719b8c9dea0edc7932cb21eb08b1b7678ade86ebb6b8ef5db56706'
 group by r.project,r.id,e.category
)
select project,id as run,bool_and(ok and delta is not null) ready,
 case when bool_and(ok and delta is not null) then jsonb_object_agg(category,delta) else '{}'::jsonb end scores
from paired group by project,id;
comment on view route_evidence is '最新固定题库的八类成对质量差。缺组、格式失败或缺计价时整批停用';
comment on column route_evidence.project is '评测项目';
comment on column route_evidence.run is '最新评测编号';
comment on column route_evidence.ready is '双模型格式、覆盖和计价检查是否通过';
comment on column route_evidence.scores is '按类别记录完整模型领先的百分点';
