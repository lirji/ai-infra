create table tenant (
 code text primary key, title text not null, version bigint not null default 1,
 enabled boolean not null default true
);
comment on table tenant is '管理身份与资源的租户边界';
comment on column tenant.code is '不可变租户代码';
comment on column tenant.title is '显示名称';
comment on column tenant.version is '成员和状态变更的乐观锁版本';
comment on column tenant.enabled is '是否允许成员访问';
insert into tenant(code,title) select distinct tenant,tenant from project;
alter table project add constraint tenant_fk foreign key(tenant) references tenant;
create unique index tenant_project_name on project(tenant,name);
create sequence tenant_project_id start 3;
select setval('tenant_project_id',greatest(2,max(id))) from project;

create table console_account (
 login text primary key, digest text, check((login in ('team','finance','viewer'))=(digest is null)),
 check(login=lower(login) and login!='admin')
);
comment on table console_account is '本地控制台身份，平台管理员独立保管';
comment on column console_account.login is '规范化全局账号';
comment on column console_account.digest is 'BCrypt 密码摘要，内置账号由环境提供凭据';
insert into console_account(login) values('team'),('finance'),('viewer');

create table tenant_member (
 tenant text references tenant, login text references console_account,
 role text not null check(role in ('OWNER','MAINTAINER','OPERATOR','VIEWER','FINANCE')),
 primary key(tenant,login)
);
comment on table tenant_member is '同一身份在各租户独立授权';
comment on column tenant_member.tenant is '租户代码';
comment on column tenant_member.login is '成员账号';
comment on column tenant_member.role is '负责人、操作员、观察员或财务';
insert into tenant_member values('beta','team','MAINTAINER'),('beta','viewer','VIEWER'),('beta','finance','FINANCE');
alter table api_key add column issued_by text;
comment on column api_key.issued_by is '签发账号，历史未归属密钥为空';
create index issued_key_owner on api_key(project,issued_by) where not revoked;

create table tenant_event(
 id uuid primary key, tenant text not null references tenant, actor text not null,
 action text not null, subject text not null, created timestamptz not null default now()
);
comment on table tenant_event is '租户生命周期与成员变更审计，不含凭据';
comment on column tenant_event.id is '操作关联编号';
comment on column tenant_event.tenant is '操作所属租户';
comment on column tenant_event.actor is '已认证操作者';
comment on column tenant_event.action is '操作类型或目标角色';
comment on column tenant_event.subject is '成员账号或项目名称';
comment on column tenant_event.created is '操作时间';
create index tenant_event_time on tenant_event(tenant,created desc);
alter table project add constraint project_scope unique(tenant,id);
alter table tenant_member add column project_id integer,add column expires timestamptz,
 add foreign key(tenant,project_id) references project(tenant,id),
 add check(role!='OWNER' or (project_id is null and expires is null));
comment on column tenant_member.project_id is '限制到一个所属项目，空表示整个租户';
comment on column tenant_member.expires is '授权绝对截止时间，空表示长期';
