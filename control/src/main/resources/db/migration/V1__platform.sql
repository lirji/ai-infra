create table project (
    id int primary key,
    tenant text not null,
    name text not null,
    revision bigint not null default 1
);
comment on table project is '项目与租户边界';
comment on column project.id is '项目编号';
comment on column project.tenant is '租户代号';
comment on column project.name is '项目名称';
comment on column project.revision is '当前路由版本';

create table deployment (
    id uuid primary key,
    project int references project not null,
    provider text not null,
    model text not null,
    created timestamptz default now(),
    unique(project,id),
    unique(project,provider,model)
);
comment on table deployment is '不可变模型渠道绑定';
comment on column deployment.id is '部署编号';
comment on column deployment.project is '所属项目';
comment on column deployment.provider is '渠道编码';
comment on column deployment.model is '上游模型名';
comment on column deployment.created is '登记时间';

create table route_revision (
    project int references project,
    revision bigint,
    deployment uuid not null,
    idem uuid not null,
    created timestamptz default now(),
    foreign key(project,deployment) references deployment(project,id),
    primary key(project,revision),
    unique(project,idem)
);
comment on table route_revision is '发布记录';
comment on column route_revision.project is '所属项目';
comment on column route_revision.revision is '发布版本';
comment on column route_revision.deployment is '部署编号';
comment on column route_revision.idem is '幂等标识';
comment on column route_revision.created is '发布时间';

create table api_key (
    id uuid primary key,
    project int references project not null,
    digest text unique not null,
    label text not null,
    expires timestamptz not null,
    revoked boolean default false,
    unique(project,id)
);
comment on table api_key is '推理访问凭证';
comment on column api_key.id is '凭证编号';
comment on column api_key.project is '所属项目';
comment on column api_key.digest is '随机密钥摘要';
comment on column api_key.label is '凭证名称';
comment on column api_key.expires is '到期时间';
comment on column api_key.revoked is '是否撤销';

create table policy (
    id int primary key check(id=1),
    version bigint not null,
    ack bigint not null,
    seen timestamptz
);
comment on table policy is '全局快照时钟';
comment on column policy.id is '单例编号';
comment on column policy.version is '策略版本';
comment on column policy.ack is '单网关已加载版本';
comment on column policy.seen is '最后心跳';

create table audit (
    version bigint primary key,
    project int references project,
    actor text,
    action text,
    target uuid,
    created timestamptz default now()
);
comment on table audit is '操作审计';
comment on column audit.version is '策略版本';
comment on column audit.project is '所属项目';
comment on column audit.actor is '操作主体';
comment on column audit.action is '操作编码';
comment on column audit.target is '操作对象';
comment on column audit.created is '操作时间';

create table usage_record (
    id uuid primary key,
    project int not null,
    key_id uuid not null,
    revision bigint not null,
    outcome text not null,
    input_tokens int check(input_tokens>=0),
    output_tokens int check(output_tokens>=0),
    duration_ms bigint,
    first_ms bigint,
    created timestamptz default now(),
    foreign key(project,key_id) references api_key(project,id),
    foreign key(project,revision) references route_revision(project,revision)
);
comment on table usage_record is '请求用量事实';
comment on column usage_record.id is '请求编号';
comment on column usage_record.project is '所属项目';
comment on column usage_record.key_id is '凭证编号';
comment on column usage_record.revision is '路由版本';
comment on column usage_record.outcome is '终态';
comment on column usage_record.input_tokens is '输入量未知为空';
comment on column usage_record.output_tokens is '输出量未知为空';
comment on column usage_record.duration_ms is '端到端毫秒';
comment on column usage_record.first_ms is '首文本毫秒';
comment on column usage_record.created is '接收时间';
create index usage_by_project on usage_record(project,created desc);
insert into project(id,tenant,name) values(1,'alpha','研发工作区'),(2,'beta','验证工作区');
insert into policy values(1,1,0,null);
insert into deployment(id,project,provider,model)
select gen_random_uuid(),id,'mock','mock-chat' from project;
insert into route_revision(project,revision,deployment,idem)
select project,1,id,gen_random_uuid() from deployment;
