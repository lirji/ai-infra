-- 隔离回归只具有否决权。正式证据必须另外核验原始用量和真实路由。
alter function business_ready(integer,bigint,uuid) rename to business_live_ready;
create function business_ready(p integer, base bigint, target uuid) returns boolean language sql stable as $$
    select business_live_ready(p,base,target) and exists(
        select 1 from (
            select decision,created,summary from business_review
            where project=p and mode='SANDBOX'
            order by created desc,run limit 1
        ) last_run
        where decision='SANDBOX'
          and created between now()-interval '26 hours' and statement_timestamp()
          and (summary->>'profiles')::integer=7
          and (summary->>'agreement')::numeric=1
          and (summary->>'mrr')::numeric between 0.90 and 1
          and (summary#>>'{suite,quality,recall3}')::numeric between 0.95 and 1
          and (summary#>>'{suite,quality,cases}')::integer>=48
          and (summary#>>'{suite,work,reranks}')::integer>0
          and summary#>'{suite,checks}' @> '["tenant","auth","order","sql","write-blocked","agent-order",
                                               "session-isolated","legacy-tools","eval-gate","eval-empty-blocked","workflow-approval"]'::jsonb
    )
$$;
