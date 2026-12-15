alter table route_revision
  add column percent int not null default 100 check(percent between 1 and 100),
  add column baseline bigint,
  add column automatic boolean not null default false,
  add foreign key(project,baseline) references route_revision(project,revision),
  add check((percent=100 and baseline is null) or
            (percent<100 and baseline is not null and baseline=revision-1 and not automatic));
comment on column route_revision.percent is '候选部署分配的项目密钥桶百分比，100 为全量';
comment on column route_revision.baseline is '灰度前的全量版本，按实际命中版本计量';
comment on column route_revision.automatic is '因灰度样本失败触发的自动回退';
create index usage_rollout on usage_record(project,revision,created desc,id)
  where outcome in ('SUCCEEDED','FAILED');

-- 兼容原有视图列顺序。nano 缓存单价需要保留九位美元小数。
create or replace view usage_estimate as
select u.id,u.project,u.key_id,u.revision,u.outcome,u.input_tokens,u.output_tokens,
       u.duration_ms,u.first_ms,u.created,u.cached_tokens,d.provider,d.model,
       case when d.provider='openai' and u.cached_tokens is not null then
         case d.model
           when 'gpt-4.1-mini' then round(((u.input_tokens-u.cached_tokens)*0.40+u.cached_tokens*0.10+u.output_tokens*1.60)/1000000,7)
           when 'gpt-4.1-nano' then round(((u.input_tokens-u.cached_tokens)*0.10+u.cached_tokens*0.025+u.output_tokens*0.40)/1000000,9)
         end
       end as estimated_usd
from usage_record u join route_revision r using(project,revision)
join deployment d on d.id=r.deployment;
comment on view usage_estimate is 'GPT-4.1 mini 与 nano 标准文本价格估算，明细缺失不折算';
