-- 保留原始用量和预留记录，查询侧统一采用经过审批的金额。
create view effective_usage as
select u.id,u.project,u.key_id,u.revision,u.outcome,u.input_tokens,u.output_tokens,u.duration_ms,
 u.first_ms,u.created,u.cached_tokens,u.provider,u.model,coalesce(u.estimated_usd,c.usd) estimated_usd
from usage_estimate u left join charge_review c on c.project=u.project and c.id=u.id;
comment on view effective_usage is '请求、汇总与路由报表共用的已核金额';
create index decision_rejected on decision_log(project,created) where rejected_by is not null;
create table invoice_sync(
 singleton boolean primary key default true check(singleton),state text not null,
 checked timestamptz not null default now(),success timestamptz);
comment on table invoice_sync is '仅保存导入状态，不记录来源地址和凭据';
comment on column invoice_sync.singleton is '全局单行';
comment on column invoice_sync.state is 'disabled ok failed';
comment on column invoice_sync.checked is '最后一次尝试';
comment on column invoice_sync.success is '上次成功时间';
