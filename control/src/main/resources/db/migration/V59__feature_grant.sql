-- 无默认授权。绑定项目及其租户，项目迁移后旧授权不可复用。
create table feature_grant (
    project integer not null references project(id),
    tenant_ref varchar(128) not null,
    subject_ref varchar(128) not null,
    app varchar(128) not null,
    action varchar(32) not null check(action in ('COST_READ','TASK_READ','CASE_REVIEW','EVAL_RUN','SKILL_RUN','OPS_EXPLAIN','REVIEW')),
    valid_until timestamptz not null,
    revision bigint not null check(revision>0),
    created_at timestamptz not null default now(),
    primary key(project,tenant_ref,subject_ref,app,action)
);
comment on table feature_grant is '企业拓展功能附加授权，只允许在项目权限内收窄访问';
comment on column feature_grant.project is '授权项目';
comment on column feature_grant.tenant_ref is '授权时的项目租户';
comment on column feature_grant.subject_ref is '可信身份映射后的登录主体';
comment on column feature_grant.app is '获准应用';
comment on column feature_grant.action is '受限动作编码';
comment on column feature_grant.valid_until is '授权失效时间，不含';
comment on column feature_grant.revision is '授权修订号';
comment on column feature_grant.created_at is '登记时间';
