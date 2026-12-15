-- 两条出站路径共享同一费率来源。保留 nano 的历史计量，不再开放新发布。
create table openai_text_rate (
    model text primary key,
    input_usd numeric(8,3) not null check(input_usd>0),
    cached_usd numeric(8,3) not null check(cached_usd between 0 and input_usd),
    output_usd numeric(8,3) not null check(output_usd>0)
);
comment on table openai_text_rate is '标准文本价快照 v1，仅由迁移初始化，历史价格不可覆盖';
comment on column openai_text_rate.model is 'OpenAI 模型标识';
comment on column openai_text_rate.input_usd is '每百万未缓存输入 Token 美元单价';
comment on column openai_text_rate.cached_usd is '每百万缓存输入 Token 美元单价';
comment on column openai_text_rate.output_usd is '每百万输出 Token 美元单价';
insert into openai_text_rate values
    ('gpt-4.1-mini',0.40,0.10,1.60),
    ('gpt-4.1',2.00,0.50,8.00),
    ('gpt-4.1-nano',0.10,0.025,0.40);

create or replace view usage_estimate as
select u.id,u.project,u.key_id,u.revision,u.outcome,u.input_tokens,u.output_tokens,
       u.duration_ms,u.first_ms,u.created,u.cached_tokens,d.provider,d.model,
       round(((u.input_tokens-u.cached_tokens)*price.input_usd+u.cached_tokens*price.cached_usd
           +u.output_tokens*price.output_usd)/1000000,9) as estimated_usd
from usage_record u join route_revision r using(project,revision)
join deployment d on d.id=r.deployment
left join openai_text_rate price on d.provider='openai' and price.model=d.model;
comment on view usage_estimate is '按实际命中模型计算标准文本价，未登记单价或缺失明细时为空';
