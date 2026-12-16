create table gateway_guard (
 project int primary key references project,
 version int not null check(version>0),
 mode text not null check(mode in ('OBSERVE','MASK','BLOCK')),
 outbound boolean not null,
 injection boolean not null,
 inspect boolean not null,
 key_rpm int not null check(key_rpm between 0 and 100000),
 model_rpm int not null check(model_rpm between 0 and 100000),
 model_allow text not null,
 preference text not null check(preference in ('BALANCED','QUALITY','COST','LATENCY')),
 changed timestamptz not null default now()
);
comment on table gateway_guard is '项目网关策略，未配置项目沿用现有路由';
comment on column gateway_guard.project is '项目边界';
comment on column gateway_guard.version is '乐观锁版本';
comment on column gateway_guard.mode is '敏感输入处理方式';
comment on column gateway_guard.outbound is '允许访问云端供应商';
comment on column gateway_guard.injection is '拦截已知注入特征';
comment on column gateway_guard.inspect is '仅允许通过输出检查的非流式生成';
comment on column gateway_guard.key_rpm is '每凭证每自然分钟请求上限，零不限';
comment on column gateway_guard.model_rpm is '项目内每模型每自然分钟请求上限，零不限';
comment on column gateway_guard.model_allow is '逗号分隔模型标识，空串沿用发布范围';
comment on column gateway_guard.preference is '授权候选桶内自动路由偏好';
comment on column gateway_guard.changed is '修改时间';
create table gateway_risk(
 project int not null references project, request_id uuid not null, kind text not null,
 action text not null, created timestamptz not null default now(),
 primary key(project,request_id,kind)
);
comment on table gateway_risk is '无正文的网关风控事件';
comment on column gateway_risk.project is '项目边界';
comment on column gateway_risk.request_id is '请求编号';
comment on column gateway_risk.kind is '规则编码';
comment on column gateway_risk.action is '执行结果';
comment on column gateway_risk.created is '发现时间';
create index gateway_risk_recent on gateway_risk(project,created desc);
create table gateway_ticket(
 project int not null references project, owner_key uuid not null, digest text not null,
 request_id uuid not null, model text not null, created timestamptz not null default now(),
 primary key(project,owner_key,digest)
);
comment on table gateway_ticket is '跨入口幂等占位及自然分钟计数，已出站状态未知不得重复投递';
comment on column gateway_ticket.project is '所属项目';
comment on column gateway_ticket.owner_key is '凭证编号';
comment on column gateway_ticket.digest is '幂等键摘要或服务器请求编号';
comment on column gateway_ticket.request_id is '首次请求编号';
comment on column gateway_ticket.model is '实际执行模型';
comment on column gateway_ticket.created is '占位时间';
create index gateway_ticket_window on gateway_ticket(project,created);
create table studio_revision(
 project int not null references project, kind text not null check(kind in ('PROMPT','DATASET')),
 name text not null, version int not null check(version>0), body text not null,
 actor text not null, created timestamptz not null default now(),
 primary key(project,kind,name,version)
);
comment on table studio_revision is '项目内不可变提示模板和评测样本版本';
comment on column studio_revision.project is '项目边界';
comment on column studio_revision.kind is '模板或数据集';
comment on column studio_revision.name is '项目内名称';
comment on column studio_revision.version is '递增修订号';
comment on column studio_revision.body is '模板正文或独立样本数组';
comment on column studio_revision.actor is '提交人';
comment on column studio_revision.created is '提交时间';
