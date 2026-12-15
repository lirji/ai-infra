alter table usage_record add column cached_tokens int
    check (cached_tokens is null or (input_tokens is not null and cached_tokens between 0 and input_tokens));
comment on column usage_record.cached_tokens is '输入中缓存命中的 Token，缺失为未知';

-- 固定标准文本价作为比较基准。费率单位为美元/百万 Token，不推断历史实付。
create view usage_estimate as
select u.*,d.provider,d.model,
    case when d.provider='openai' and d.model='gpt-4.1-mini' and u.cached_tokens is not null
        then round(((u.input_tokens-u.cached_tokens)*0.40+u.cached_tokens*0.10+u.output_tokens*1.60)/1000000,7)
    end as estimated_usd
from usage_record u join route_revision r using(project,revision)
join deployment d on d.id=r.deployment;
comment on view usage_estimate is '按 GPT-4.1 mini 标准文本价格快照 v1 折算，缺少明细不计价';
