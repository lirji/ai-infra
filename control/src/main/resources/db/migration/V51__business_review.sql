-- 控制台只读。只有本地受信评测任务可从追踪与独立用量生成正式记录。
create table business_review (
    run uuid primary key,
    project integer not null references project(id),
    baseline bigint not null,
    deployment uuid,
    mode text not null check(mode in ('LIVE','SANDBOX')),
    decision text not null check(decision in ('HOLD','REVIEW','SANDBOX')),
    summary jsonb not null check(jsonb_typeof(summary)='object'),
    created timestamptz not null default clock_timestamp(),
    foreign key(project,deployment) references deployment(project,id),
    foreign key(project,baseline) references route_revision(project,revision),
    check((mode='LIVE' and deployment is not null and decision<>'SANDBOX') or
          (mode='SANDBOX' and decision<>'REVIEW' and deployment is null))
);
comment on table business_review is '业务双跑和隔离回归历史，不保存对话正文';
comment on column business_review.run is '评测运行编号，重放不得刷新有效期';
comment on column business_review.project is '目标发布项目';
comment on column business_review.baseline is '目标项目稳定路由版本';
comment on column business_review.deployment is '候选部署，隔离回放无发布对象';
comment on column business_review.mode is '证据来源 LIVE 或 SANDBOX';
comment on column business_review.decision is '复核、拦截或隔离测试';
comment on column business_review.summary is '去标识质量、时延、成本、退化原因与回退建议';
comment on column business_review.created is '数据库接收时间';
create index business_review_recent on business_review(project,mode,created desc);
create table business_receipt (
    request_id uuid primary key,
    run uuid not null references business_review(run),
    side text not null check(side in ('oracle','candidate')),
    sample text not null
);
comment on table business_receipt is '一次性业务双跑凭据，使用时重新核对原始账本';
comment on column business_receipt.request_id is '独立网关用量编号，禁止跨轮重复使用';
comment on column business_receipt.run is '所属评测运行';
comment on column business_receipt.side is '基线或候选';
comment on column business_receipt.sample is '合成评测用例编号';
create index business_receipt_run on business_receipt(run);

-- 入库与发布共用同一判定。稳定版本与候选可在两个独立项目双跑。
create function business_ready(p integer, base bigint, target uuid) returns boolean language sql stable as $$
with latest as (
    select * from business_review where project=p and mode='LIVE' and deployment=target
    order by created desc,run limit 1
), checked as (
    select b.side,count(*) calls,count(distinct b.sample) cases,
        array_agg(distinct b.sample order by b.sample) ids,
        percentile_disc(0.95) within group(order by u.first_ms) first_ms,
        sum(u.estimated_usd) cost,
        bool_and(coalesce(u.outcome='SUCCEEDED' and u.provider='openai' and u.estimated_usd>=0
          and u.first_ms>=0 and u.created between now()-interval '24 hours' and r.created
          and u.project=(r.summary->'targets'->b.side->>'project')::integer
          and u.revision=(r.summary->'targets'->b.side->>'revision')::bigint
          and u.model=(r.summary->'targets'->b.side->>'model')
          and case when b.side='oracle' then u.project=p and u.revision=base
                   else u.model=d.model and d.provider='openai' and (u.project<>p or u.revision<>base) end,false)) valid
    from latest r join business_receipt b on b.run=r.run
    join deployment d on d.project=p and d.id=target
    left join effective_usage u on u.id=b.request_id
    group by b.side
)
select exists(
    select 1 from latest r,checked a,checked c,
        lateral (select r.summary->'observations'->'oracle' old_metrics,
                        r.summary->'observations'->'candidate' new_metrics) m
    where r.decision='REVIEW' and r.baseline=base and r.created between now()-interval '24 hours' and statement_timestamp()
      and a.side='oracle' and c.side='candidate' and a.valid and c.valid
      and a.cases>=5 and a.ids=c.ids and c.first_ms<=a.first_ms*1.10 and c.cost<=a.cost
      and a.calls=(old_metrics->>'calls')::integer and c.calls=(new_metrics->>'calls')::integer
      and a.cases=(old_metrics->>'cases')::integer and c.cases=(new_metrics->>'cases')::integer
      and (new_metrics->>'score')::numeric between (old_metrics->>'score')::numeric and 1
      and (new_metrics->>'p95Ms')::numeric between 0 and (old_metrics->>'p95Ms')::numeric*1.10
)
$$;
