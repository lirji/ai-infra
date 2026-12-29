-- 旧报告仍由原门禁核对。新巡检的首份观测不能给自身背书，必须另有同项目成功参照。
alter function business_ready(integer,bigint,uuid) rename to business_v54_ready;
create function business_ready(p integer, base bigint, target uuid) returns boolean language sql stable as $$
    select business_v54_ready(p,base,target) and exists(
      select 1 from (
        select run,summary,created from business_review where project=p and mode='SANDBOX'
        order by created desc,run limit 1
      ) latest
      where not (latest.summary ?| array['referenceStatus','comparisonKey','referenceRun'])
        or (latest.summary->>'referenceStatus'='FROZEN'
          and latest.summary->'reasons'='[]'::jsonb
          and latest.summary->>'comparisonKey' ~ '^[a-f0-9]{64}$'
          and exists (
            select 1 from business_review ref
            where ref.project=p and ref.mode='SANDBOX' and ref.decision='SANDBOX'
              and ref.run::text=latest.summary->>'referenceRun' and ref.created<latest.created
              and ref.summary->>'comparisonKey'=latest.summary->>'comparisonKey'
              and ref.summary#>>'{suite,operations,usdPerTask}'=latest.summary#>>'{reference,usdPerTask}'
              and ref.summary#>'{suite,p95Ms}'=latest.summary#>'{reference,p95Ms}'
              and ref.summary#>'{suite,quality,mrr}'=latest.summary#>'{reference,mrr}'
              and ref.summary#>'{suite,quality,recall3}'=latest.summary#>'{reference,recall3}'
          ))
    )
$$;
