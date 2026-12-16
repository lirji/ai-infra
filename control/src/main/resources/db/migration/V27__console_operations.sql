alter table console_session add column public_id uuid not null default gen_random_uuid() unique,
 add column browser text not null default '未知', add column issued_at timestamptz;
alter table console_session alter column issued_at set default now();
comment on column console_session.public_id is '管理操作随机编号，不能用于认证';
comment on column console_session.browser is '签发时浏览器类别，不保存原始标识';
comment on column console_session.issued_at is '签发时间，升级前的会话为空';

create table routing_archive (
 project integer references project, version integer not null, gap integer not null,
 cutoff numeric(5,4) not null, shadow boolean not null, warning integer not null,
 approved_run uuid, archived timestamptz not null default now(), primary key(project,version)
);
comment on table routing_archive is '路由策略变更前快照';
comment on column routing_archive.project is '所属项目';
comment on column routing_archive.version is '被替换版本';
comment on column routing_archive.gap is '容忍质量差距百分点';
comment on column routing_archive.cutoff is '向量相似度阈值';
comment on column routing_archive.shadow is '原始观察模式';
comment on column routing_archive.warning is '预算预警百分比';
comment on column routing_archive.approved_run is '原评测编号，恢复时必须仍有效';
comment on column routing_archive.archived is '被替换时间';
