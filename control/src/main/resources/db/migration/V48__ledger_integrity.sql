-- 已发布的缓存与原始账务事实分别检查。签名只用于检测差异，授权、收费和数据修复不依赖它。
-- 归属标签只进入实际计费日。存在预留的标签由预留行记录，避免跨日回执复用旧的标签摘要。
create or replace function ledger_signature(p int,d date) returns jsonb
language sql stable set datestyle='ISO, YMD' set timezone='UTC' as $$
    select jsonb_build_object(
        'usage',(select array[count(*),coalesce(sum(hashtextextended(row_to_json(t)::text,0)),0)]
          from (
            select u.id,u.project,u.key_id,u.revision,u.outcome,u.input_tokens,u.output_tokens,u.cached_tokens,
                   u.estimated_usd,u.duration_ms,u.first_ms,u.created,tags.client_tag
            from (
                select id,project,key_id,revision,outcome,input_tokens,output_tokens,cached_tokens,
                       estimated_usd,duration_ms,first_ms,created
                from effective_usage where project=p and d<>'-infinity'
                  and created>=d::timestamp at time zone 'UTC' and created<(d+1)::timestamp at time zone 'UTC'
                union all
                select id,project,key_id,revision,outcome,input_tokens,output_tokens,cached_tokens,
                       estimated_usd,duration_ms,first_ms,created
                from effective_usage where project=p and d='-infinity' and created is null
            ) u left join decision_log tags on tags.project=p and tags.id=u.id and tags.client_tag is not null
              and not exists(select from reservation where project=p and id=tags.id)
          ) t),
        'holds',(select array[count(*),coalesce(sum(hashtextextended(row_to_json(t)::text,0)),0)]
          from (
            select r.id,r.project,r.owner_key,r.held_usd,r.closed,r.used,r.budget,r.started,tags.client_tag
            from reservation r left join decision_log tags on tags.project=p and tags.id=r.id and tags.client_tag is not null
            where r.project=p and r.started>=d::timestamp at time zone 'UTC' and r.started<(d+1)::timestamp at time zone 'UTC'
          ) t),
        'reviews',(select array[count(*),coalesce(sum(hashtextextended(row_to_json(t)::text,0)),0)]
          from (select id,project,usd,approved,digest from charge_review where project=p and approved>=d::timestamp at time zone 'UTC'
              and approved<(d+1)::timestamp at time zone 'UTC') t),
        'invoices',(select array[count(*),coalesce(sum(hashtextextended(row_to_json(t)::text,0)),0)]
          from (select project,billed,model,kind,usd,digest from invoice_line where project=p and billed=d) t),
        'embedding',(select array[count(*),coalesce(sum(hashtextextended(row_to_json(t)::text,0)),0)]
          from (select project,billed,model,tokens,unresolved from embedding_day where project=p and billed=d) t)
    )
$$;

-- 旧版摘要的字段集不同。仅失效可重建的投影，由现有领取逻辑分批重算，切换期间读明细。
update ledger_day set refreshed=null where refreshed is not null;

-- 深度核验还检查被意外删除的分区、缓存内容与原始金额。普通采样仅重算尚未发布的日期。
create or replace function ledger_fingerprint(deep_check boolean default false) returns jsonb language sql stable as $$
    with days as materialized (
        select s.project,s.billed,s.ready,l.signature saved,l.usage_reference,
               case when s.ready and l.signature is not null and not deep_check then l.signature
                    else ledger_signature(s.project,s.billed) end proof
        from ledger_state s join ledger_day l using(project,billed)
    ), sources as (
        select name,coalesce(sum((proof->name->>0)::bigint),0) n,
               coalesce(sum((proof->name->>1)::numeric),0) checksum,
               max(billed) filter(where (proof->name->>0)::bigint>0) last_day
        from unnest(array['usage','holds','reviews','invoices','embedding']) name left join days on true
        group by name
    ), totals as materialized (
        -- 以双侧日期并集为准。完全没有用量的预留日不要求存在用量汇总行。
        select u.project is null and (d.proof->'usage'->>0)::bigint>0 as missing,
               u.measures,d.usage_reference,d.ready,
               case when d.ready and not deep_check and d.usage_reference is distinct from null then d.usage_reference
                    when (deep_check and d.ready) or u.measures is distinct from null
                    then measure_usage(coalesce(u.project,d.project),coalesce(u.billed,d.billed)) end as expected
        from usage_day u full join days d using(project,billed)
    ), drift as (
        select count(*) n from totals where missing
           or (measures is distinct from null and measures is distinct from expected)
           or (deep_check and ready and usage_reference is distinct from expected)
    ), missing as (
        select project,billed from (
            select project,utc_billing_day(created) billed from usage_record
            union select project,utc_billing_day(started) from reservation
            union select project,utc_billing_day(approved) from charge_review
            union select project,billed from invoice_line
            union select project,billed from embedding_day
        ) x except select project,billed from days
    ), actual as (
        select c.* from ledger_projection c join days using(project,billed) where ready
    ), expected as (
        select c.* from days d cross join lateral calculate_ledger(d.project,d.billed) c where ready
    ), samples as (
        -- 未就绪日期的旧样本不会参与异常计算，避免把正常的后台重建报告为损坏。
        select s.* from ledger_sample s join days using(project,billed) where ready
    ), boundaries as (
        select s.* from days d cross join lateral token_window(d.project,d.billed) s where ready
    )
    select jsonb_object_agg(name,jsonb_build_array(n,checksum)) || jsonb_build_object(
        'watermark',jsonb_build_array((select version from policy),
              jsonb_agg(jsonb_build_array(n,last_day) order by name collate "C")),
        'drift',(select n from drift) + case when deep_check then
             (select count(*) from missing)
           + (select count(*) from days where ready and proof is distinct from saved)
           + (select count(*) from (
                (table actual except all table expected) union all (table expected except all table actual)
             ) delta)
           + (select count(*) from (
                (table samples except all table boundaries) union all (table boundaries except all table samples)
             ) sample_delta)
        else 0 end)
    from sources
$$;
