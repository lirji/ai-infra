alter table decision_log add column cache_task text,add column cluster_id text,add column phrase_id text,
 add column embedding_tokens integer,add column quarantined boolean,add column client_tag text;
comment on column decision_log.cache_task is '任务意图编码';
comment on column decision_log.cluster_id is '密钥内语义主题簇';
comment on column decision_log.phrase_id is '密钥内问法去重标识';
comment on column decision_log.embedding_tokens is '本次在线缓存嵌入量，负数表示用量不确定';
comment on column decision_log.quarantined is '阻止污染内容复用';
comment on column decision_log.client_tag is '调用方自报终端用户代号的密钥内摘要，仅用于成本分组';
create table answer_review(
 project int references project,id uuid references usage_record(id),question text not null,rubric text not null,
 answer text not null,judge_a int not null check(judge_a between 0 and 2),judge_b int not null check(judge_b between 0 and 2),
 score int check(score between 0 and 2),note text,actor text,reviewed timestamptz,primary key(project,id)
);
comment on table answer_review is '仅存公开评测题的匿名候选和两模型独立判分';
comment on column answer_review.project is '项目';
comment on column answer_review.id is '候选请求';
comment on column answer_review.question is '公开试题';
comment on column answer_review.rubric is '判分标准';
comment on column answer_review.answer is '公开候选';
comment on column answer_review.judge_a is '第一裁判分';
comment on column answer_review.judge_b is '第二裁判分';
comment on column answer_review.score is '人工终评';
comment on column answer_review.note is '复核依据';
comment on column answer_review.actor is '审核人';
comment on column answer_review.reviewed is '审核时间';
create table charge_review(
 project int references project,id uuid references usage_record(id),usd numeric(20,9) not null check(usd>=0),
 digest text not null,actor text not null,note text not null,approved timestamptz default now() not null,primary key(project,id)
);
comment on table charge_review is '按已结束 UTC 账期核对并审批的唯一缺失金额，不改写供应商用量';
comment on column charge_review.project is '项目';
comment on column charge_review.id is '失败请求';
comment on column charge_review.usd is '确认费用';
comment on column charge_review.digest is '账单文件摘要';
comment on column charge_review.actor is '审批人';
comment on column charge_review.note is '审批依据';
comment on column charge_review.approved is '审批时间';
create or replace view spend_line as
select coalesce(r.project,u.project) project,coalesce(r.id,u.id) id,coalesce(u.model,'unknown') model,
 coalesce(u.key_id,r.owner_key) key_id,coalesce(r.started,u.created) started,
 (coalesce(r.started,u.created) at time zone 'UTC')::date billed,coalesce(u.estimated_usd,c.usd) estimated_usd,
 case when u.estimated_usd is null and c.usd is null then r.held_usd end pending,coalesce(u.outcome,'UNRESOLVED') outcome
 from usage_estimate u full join reservation r on r.project=u.project and r.id=u.id
 left join charge_review c on c.project=u.project and c.id=u.id
 where u.provider='openai' or r.held_usd is not null;
create view charge_candidate as
select s.project,s.id,i.digest,i.usd-coalesce(b.estimate,0) proposed
from spend_line s join invoice_line i using(project,model,billed)
join billing_compare b using(project,model,billed,kind)
where i.kind='chat' and b.unresolved=1 and s.outcome='FAILED' and s.estimated_usd is null
 and s.billed<(now() at time zone 'UTC')::date and i.usd-coalesce(b.estimate,0) between 0 and s.pending;
comment on view charge_candidate is '账单齐全、仅一笔失败待核、差额在冻结上限内才允许审批';
