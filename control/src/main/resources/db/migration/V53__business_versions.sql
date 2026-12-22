-- 发布时重查最新检索清单、合成契约版本和每笔推理实际使用的提示词，禁止旧证明跨版本复用。
alter function business_ready(integer,bigint,uuid) rename to business_portfolio_ready;
create function business_ready(p integer, base bigint, target uuid) returns boolean language sql stable as $$
with live as (
    select run,summary from business_review where project=p and mode='LIVE' and deployment=target
    order by created desc,run limit 1
), sandbox as (
    select baseline,summary->'suite' suite from business_review where project=p and mode='SANDBOX'
    order by created desc,run limit 1
)
select business_portfolio_ready(p,base,target) and exists (
    select 1 from live l cross join sandbox s
    where s.baseline=base and s.suite->>'version' ~ '^[0-9a-f]{64}$'
      and s.suite->>'version'=l.summary->>'knowledgeDigest'
      and s.suite->>'contract' ~ '^[0-9a-f]{64}$' and s.suite->>'contract'=l.summary->>'contract'
      and s.suite->'portfolio'='{"customer":150,"rag":200,"dialog":100,"agent":150,"sql":150,"workflow":100,"security":100,"fault":100}'::jsonb
      and not exists (
          select 1 from business_receipt b
          left join decision_log d on d.id=b.request_id
          left join lateral (select version,created,percent from prompt_revision where project=d.project
                             order by version desc limit 1) pr on true
          where b.run=l.run and (
              d.id is null or d.project is distinct from (l.summary->'targets'->b.side->>'project')::integer
              or d.model is distinct from (l.summary->'targets'->b.side->>'model')
              or d.status<>200 or d.prompt<>coalesce(pr.version,0)
              or pr.percent<100 or d.created<pr.created
          )
      )
)
$$;
