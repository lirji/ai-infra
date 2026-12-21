-- 首日仅统计截止时刻及之后的明细。将可空参数转换为独立的索引下界，避免逐行过滤完整 UTC 日。
-- 有预留时只按授予时间判断，跨日回执不影响归属。无时间的独立回执仅在没有截止时刻时参与整账核对。
create or replace function calculate_ledger(p int,d date,cutoff timestamptz default null)
returns setof ledger_projection language sql stable rows 16 as $$
    with source as (
        select r.id,coalesce(u.model,'unknown') model,coalesce(u.key_id,r.owner_key) key_id,r.started,
            u.estimated_usd,case when u.estimated_usd is null then r.held_usd end pending,
            coalesce(u.outcome,'UNRESOLVED') outcome
        from reservation r left join effective_usage u on u.project=p and u.id=r.id
        where r.project=p and d<>'-infinity' and r.started>=d::timestamp at time zone 'UTC'
          and r.started>=coalesce(cutoff,'-infinity'::timestamptz)
          and r.started<(d+1)::timestamp at time zone 'UTC'
          and (u.provider='openai' or r.held_usd is not null)
        union all
        select u.id,u.model,u.key_id,u.created,u.estimated_usd,null,u.outcome
        from (
            select id,model,key_id,created,estimated_usd,outcome from effective_usage
            where project=p and provider='openai' and d<>'-infinity'
              and created>=d::timestamp at time zone 'UTC'
              and created>=coalesce(cutoff,'-infinity'::timestamptz)
              and created<(d+1)::timestamp at time zone 'UTC'
            union all
            select id,model,key_id,created,estimated_usd,outcome from effective_usage
            where project=p and provider='openai' and d='-infinity' and cutoff is null and created is null
        ) u where not exists(select from reservation r where r.project=p and r.id=u.id)
    ), lines as materialized (
        select s.id,s.model,s.key_id,t.client_tag,s.started,s.estimated_usd,s.pending,s.outcome
        from source s left join decision_log t on t.project=p and t.id=s.id and t.client_tag is not null
    )
    select p,d,model,key_id,client_tag,count(*),count(*) filter(where outcome='SUCCEEDED'),
           sum(estimated_usd),sum(pending),count(*) filter(where estimated_usd is null),
           null::uuid,null::timestamptz,null::text
    from lines group by model,key_id,client_tag
    union all
    select p,d,model,null,null,null,null,null,pending,null,id,started,outcome
    from lines where estimated_usd is null
$$;

comment on function calculate_ledger(int,date,timestamptz) is '按 UTC 账期重算汇总与待核明细，非空下界包含该时刻';
