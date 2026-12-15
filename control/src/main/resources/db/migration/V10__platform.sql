create table batch_import (
 source text primary key,
 created timestamptz not null default now()
);
comment on table batch_import is '旧批次只读迁移记录';
comment on column batch_import.source is '导入源';
comment on column batch_import.created is '事务提交批次时间';
create table gateway_node (
 node text primary key,
 version bigint not null,
 workers int not null,
 queued int not null,
 backlog int not null,
 seen timestamptz not null
);
comment on table gateway_node is '网关策略确认与心跳';
comment on column gateway_node.node is '节点名';
comment on column gateway_node.version is '应用的策略版本';
comment on column gateway_node.workers is '六秒内活跃工作节点';
comment on column gateway_node.queued is '待执行条目';
comment on column gateway_node.backlog is '待上报用量记录';
comment on column gateway_node.seen is '最后上报时间';
create table routing_policy (
 project integer primary key references project,
 version int not null default 1,
 gap int not null default 2 check(gap between 0 and 20),
 cutoff numeric(5,4) not null default 0.754 check(cutoff between 0.75 and 1),
 shadow boolean not null default true,
 warning int not null default 80 check(warning between 1 and 100)
);
comment on table routing_policy is '项目选模与缓存策略';
comment on column routing_policy.project is '所属项目';
comment on column routing_policy.version is '乐观锁版本';
comment on column routing_policy.gap is '可接受的质量差距百分点';
comment on column routing_policy.cutoff is '向量阈值下限';
comment on column routing_policy.shadow is '仅记录建议，不实际改变路由';
comment on column routing_policy.warning is '日预算预警百分比';
insert into routing_policy(project) select id from project;
create table prompt_revision (
 project integer references project,
 version integer not null,
 body text not null check(length(body) between 1 and 1200),
 percent int not null check(percent between 0 and 100),
 baseline int,
 actor text not null,
 created timestamptz not null default now(),primary key(project,version),foreign key(project,baseline) references prompt_revision(project,version)
);
comment on table prompt_revision is '不可变提示词版本';
comment on column prompt_revision.project is '所属项目';
comment on column prompt_revision.version is '项目内递增版本';
comment on column prompt_revision.body is '提示文本';
comment on column prompt_revision.percent is '新版本生效百分比';
comment on column prompt_revision.baseline is '稳定版本';
comment on column prompt_revision.actor is '发布人';
comment on column prompt_revision.created is '发布时间';
create table decision_log (
 id uuid primary key,
 project integer references project,
 node text not null,
 model text not null,
 category text not null,
 proposed text not null,
 reason text not null,
 source text not null,
 saved bigint not null,
 duration int not null,
 policy int not null,
 prompt int not null,
 status int not null,
 trace text not null,
 created timestamptz not null default now()
);
comment on table decision_log is '路由和缓存决策，无输入及回答正文';
comment on column decision_log.id is '请求编号';
comment on column decision_log.project is '所属项目';
comment on column decision_log.node is '网关节点';
comment on column decision_log.model is '实际模型';
comment on column decision_log.category is '任务类别';
comment on column decision_log.proposed is '建议模型';
comment on column decision_log.reason is '选模依据';
comment on column decision_log.source is '缓存层或生成';
comment on column decision_log.saved is '节省估算纳美元';
comment on column decision_log.duration is '全程毫秒';
comment on column decision_log.policy is '策略版本';
comment on column decision_log.prompt is '提示版本，零表示未采用';
comment on column decision_log.status is '请求响应状态';
comment on column decision_log.trace is '追踪编号';
comment on column decision_log.created is '创建时间';
create index decision_project_time on decision_log(project,created desc);
create table suite_run (
 id uuid primary key,
 project integer references project,
 digest text not null,
 dataset jsonb not null,
 reports jsonb not null,
 pairs jsonb not null,
 created timestamptz not null default now()
);
comment on table suite_run is '版本化基准评测';
comment on column suite_run.id is '评测运行编号';
comment on column suite_run.project is '所属项目';
comment on column suite_run.digest is '合成题库摘要';
comment on column suite_run.dataset is '题目与标准答案';
comment on column suite_run.reports is '各模型逐题评分及用量编号';
comment on column suite_run.pairs is '缓存样本相似度与判定';
comment on column suite_run.created is '导入时间';
create view suite_summary as
select r.id,r.project,r.created,r.digest, x->>'group' category,x->>'model' model,
 count(*) packs, sum(jsonb_array_length(x->'ids')) total,
 sum(jsonb_array_length(jsonb_path_query_array(x->'scores','$[*] ? (@ == true)'))) correct,
 count(*) filter(where (x->>'valid')::boolean is not true) invalid,
 count(u.estimated_usd) priced,sum(u.estimated_usd) usd,
 percentile_disc(0.95) within group(order by u.duration_ms) p95
from suite_run r cross join lateral jsonb_array_elements(reports) x
left join usage_estimate u on u.id=(x->>'rid')::uuid and u.project=r.project and u.model=x->>'model' and u.provider='openai'
group by r.id,category,x->>'model';
comment on view suite_summary is '按真实账本模型和请求编号核验组卷费用及正确数';
alter table api_key add column cap_usd numeric(12,7) not null default 0 check(cap_usd>=0);
comment on column api_key.cap_usd is '凭证 UTC 日生成费用上限，零表示跟随项目限制';
alter table reservation add column owner_key uuid;
comment on column reservation.owner_key is '生成预留所属凭证，历史预留可能缺失';
alter table reservation add foreign key(project,owner_key) references api_key(project,id);
create index reservation_key_day on reservation(project,owner_key,started);
create view key_day as
select project,owner_key,coalesce(sum(estimated_usd),0) spent,
 coalesce(sum(held_usd) filter(where estimated_usd is null),0) pending
from (
 select coalesce(r.project,u.project) project,coalesce(r.owner_key,u.key_id) owner_key,r.held_usd,u.estimated_usd
 from reservation r full join usage_estimate u on r.project=u.project and r.id=u.id
 where (r.held_usd is not null or u.provider='openai') and coalesce(r.started,u.created)>=date_trunc('day',statement_timestamp(),'UTC')
) money group by project,owner_key;
comment on view key_day is '按 UTC 日统计每把密钥的已知与未知生成金额';
