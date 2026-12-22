-- 发布时重查最新检索清单、合成契约版本和每笔推理实际使用的提示词，禁止旧证明跨版本复用。
alter function business_ready(integer,bigint,uuid) rename to business_v53_ready;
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
      and s.suite->>'artifactDigest' ~ '^[0-9a-f]{64}$'
      and s.suite->>'artifactDigest'=l.summary->>'artifactDigest'
      and s.suite->'portfolio'='{"linked":4000,"customer":150,"rag":200,"dialog":100,"agent":150,"sql":150,"workflow":100,"security":100,"fault":100}'::jsonb
      and not exists (
          select 1 from business_receipt b
          left join decision_log d on d.id=b.request_id
          left join route_revision rr on rr.project=d.project
                    and rr.revision=(l.summary->'targets'->b.side->>'revision')::bigint
          left join lateral (select version,created,percent from prompt_revision where project=d.project
                             order by version desc limit 1) pr on true
          where b.run=l.run and (
              d.id is null or d.project is distinct from (l.summary->'targets'->b.side->>'project')::integer
              or d.model is distinct from (l.summary->'targets'->b.side->>'model')
              or rr.deployment is null
              or rr.deployment::text is distinct from (l.summary->'targets'->b.side->>'deployment')
              or d.prompt::text is distinct from (l.summary->'targets'->b.side->>'prompt')
              or d.status<>200 or d.prompt<>coalesce(pr.version,0)
              or pr.percent<100 or d.created<pr.created
          )
      )
)
$$;

alter table quality_case add column source_review uuid,
 add column failure_kind text check(failure_kind in ('RETRIEVAL','REASONING','TOOL','FORMAT')),
 add constraint review_source_pair check((source_review is null)=(failure_kind is null)),
 add constraint once_per_review unique(project,source_review);
comment on column quality_case.source_review is '源终评请求，仅用于人工确认的公开低分题';
comment on column quality_case.failure_kind is '首次入库的人工归因，检索、推理、工具或格式';
