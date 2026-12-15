create table tenant_role (
 tenant text references tenant, code text check(code ~ '^C_[A-Z][A-Z0-9_]{0,29}$'),
 title text not null, actions text[] not null, hours int not null check(hours between 1 and 720),
 primary key(tenant,code),
 check(cardinality(actions)>0 and actions <@ array['MONITOR','WORKSPACE','BILLING','KEYS','RELEASE'])
);
comment on table tenant_role is '租户可委派的自定义角色';
comment on column tenant_role.tenant is '角色所属租户';
comment on column tenant_role.code is '租户内唯一角色代码';
comment on column tenant_role.title is '角色展示名';
comment on column tenant_role.actions is '允许的项目动作集合';
comment on column tenant_role.hours is '签发密钥的最长有效小时数';
alter table tenant_member drop constraint tenant_member_role_check,
 add column projects integer[], add column starts timestamptz,
 add column custom_code text generated always as (case when left(role,2)='C_' then role end) stored,
 add foreign key(tenant,custom_code) references tenant_role(tenant,code),
 add check(role in ('OWNER','MAINTAINER','OPERATOR','VIEWER','FINANCE') or custom_code is not null),
 add check(role!='OWNER' or (projects is null and starts is null)),
 add check(expires>starts), add check(projects is null or cardinality(projects)>0);
comment on column tenant_member.projects is '指定项目集合，空值继承全部项目';
comment on column tenant_member.starts is '最早授权时间，空值立即生效';
comment on column tenant_member.custom_code is '按租户关联自定义角色，内置角色为空';
update tenant_member set projects=array[project_id] where project_id is not null;
create table enterprise_identity(
 issuer text, subject text, login text unique not null references console_account,
 primary key(issuer,subject)
);
comment on table enterprise_identity is '由平台管理员登记的企业身份';
comment on column enterprise_identity.issuer is '受信任的签发方';
comment on column enterprise_identity.subject is '签发方内稳定用户标识';
comment on column enterprise_identity.login is '仅供企业登录的本地授权主体';

-- 所有授权入口复用同一个有效范围，项目与租户联合匹配。
create view effective_member as
 select m.login,m.tenant,m.role,p.id project,m.expires,r.actions,r.hours,r.title
 from tenant_member m join project p on p.tenant=m.tenant
 join tenant t on t.code=m.tenant and t.enabled
 left join tenant_role r on r.tenant=m.tenant and r.code=m.custom_code
 where (m.projects is null or p.id=any(m.projects))
 and (m.project_id is null or p.id=m.project_id)
 and (m.starts is null or m.starts<=statement_timestamp())
 and (m.expires is null or m.expires>statement_timestamp());
