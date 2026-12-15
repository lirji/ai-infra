create table incident (
 id uuid primary key, project int not null references project, rule text not null, stage text not null check(stage in ('ACK','CLOSED')),
 actor text not null, opened timestamptz not null default now(), closed timestamptz, resolution text
);
comment on table incident is '项目告警确认与恢复记录';
comment on column incident.id is '处置编号';
comment on column incident.project is '处置项目';
comment on column incident.rule is '平台告警名称';
comment on column incident.stage is '已确认或已关闭';
comment on column incident.actor is '确认人';
comment on column incident.opened is '首次确认时间';
comment on column incident.closed is '关闭时间';
comment on column incident.resolution is '处置结论';
create unique index incident_once on incident(project,rule) where closed is null;
create table cost_owner (
 project int not null, key_id uuid not null, department text not null, principal text not null, version int not null,
 primary key(project,key_id), foreign key(project,key_id) references api_key(project,id)
);
comment on table cost_owner is '密钥当前归属映射，变更按当前口径重算历史';
comment on column cost_owner.project is '项目';
comment on column cost_owner.key_id is '密钥编号，不存凭据';
comment on column cost_owner.department is '部门名称';
comment on column cost_owner.principal is '内部负责人代号';
comment on column cost_owner.version is '配置版本';
create table invoice_line(
 project int not null references project, billed date not null, model text not null,
 kind text not null check(kind in ('chat','embedding')), usd numeric(20,9) not null check(usd>=0),
 digest text not null, imported timestamptz not null default now(),
 primary key(project,billed,model,kind)
);
comment on table invoice_line is '供应商导出日账单，相同金额幂等，不自动冲销预留';
comment on column invoice_line.project is '已映射到的内部项目';
comment on column invoice_line.billed is 'UTC 账单日';
comment on column invoice_line.model is '模型标识';
comment on column invoice_line.kind is '生成或嵌入';
comment on column invoice_line.usd is '账单美元';
comment on column invoice_line.digest is '源文件摘要';
comment on column invoice_line.imported is '导入时间';
create table embedding_day(
 project int not null references project, billed date not null, model text not null, tokens bigint not null, unresolved bigint not null,
 primary key(project,billed,model)
);
comment on table embedding_day is '向量库嵌入日汇总';
comment on column embedding_day.project is '项目';
comment on column embedding_day.billed is 'UTC 日期';
comment on column embedding_day.model is '嵌入模型';
comment on column embedding_day.tokens is '已知令牌';
comment on column embedding_day.unresolved is '未知调用次数';
create table scale_result (
 project int not null references project, run uuid not null, digest text not null, created timestamptz not null default now(), report jsonb not null, primary key(project,run)
);
comment on table scale_result is '已核验的万题离线结果，不自动改变灰度策略';
comment on column scale_result.project is '项目';
comment on column scale_result.run is '运行批次';
comment on column scale_result.digest is '题库指纹';
comment on column scale_result.created is '导入时间';
comment on column scale_result.report is '汇总与匿名判定';
create index decision_by_time on decision_log(project,created desc);
create index if not exists usage_by_time on usage_record(project,created desc);
create view spend_line as
select coalesce(r.project,u.project) project,coalesce(r.id,u.id) id,coalesce(u.model,'unknown') model,
 coalesce(u.key_id,r.owner_key) key_id,coalesce(r.started,u.created) started,
 (coalesce(r.started,u.created) at time zone 'UTC')::date billed, u.estimated_usd,
 case when u.estimated_usd is null then r.held_usd end pending,coalesce(u.outcome,'UNRESOLVED') outcome
 from usage_estimate u full join reservation r on r.project=u.project and r.id=u.id
 where u.provider='openai' or r.held_usd is not null;
comment on view spend_line is '生成对账与成本分摊的统一 UTC 明细';
create view billing_compare as
with costs as (
 select project,billed,model,'chat' kind,sum(estimated_usd) estimate,count(*) filter(where estimated_usd is null) unresolved
 from spend_line group by project,billed,model
 union all select project,billed,model,'embedding',tokens*0.00000002,unresolved from embedding_day
)
select project,billed,model,kind,estimate,usd,unresolved,
 case when usd is null or estimate is null or unresolved>0 then 'INCOMPLETE'
      when usd=estimate then 'MATCH' else 'DIFFERENCE' end status,
 case when unresolved=0 then usd-estimate end delta
 from costs full join invoice_line using(project,billed,model,kind);
comment on view billing_compare is '缺账单或含未知记录时不计算差额';
