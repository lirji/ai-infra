-- 区分供应商输入折扣和跳过生成的本地复用。结果为估算，不能冲减真实账单。
begin read only;
select project,model,count(*) requests,count(*) filter(where cached_tokens>0) prefix_hits,
 sum(cached_tokens) cached_tokens,round(sum(cached_tokens*(input_usd-cached_usd))/1000000,9) prefix_usd
from effective_usage join openai_text_rate using(model)
where created>=now()-interval '30 days' and outcome='SUCCEEDED' and provider='openai'
group by project,model order by project,model;
select project,source,count(*) hits,sum(saved)/1000000000.0 gross_usd,
 count(rejected_by) disputed
from decision_log where created>=now()-interval '30 days' and source not in ('generation','rejected')
group by project,source order by project,source;
select project,sum(greatest(embedding_tokens,0))*0.00000002 recorded_embedding_usd,
 count(*) filter(where embedding_tokens<0) unknown_calls
from decision_log where created>=now()-interval '30 days' group by project order by project;
commit;
