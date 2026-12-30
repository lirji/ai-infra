alter table feature_grant add column ops_stamp uuid;
comment on column feature_grant.ops_stamp is '运维功能授权代际，修改或重授即更换';
update feature_grant set ops_stamp=gen_random_uuid() where action='OPS_EXPLAIN';
create function rotate_ops_stamp() returns trigger language plpgsql as $$
begin
    if new.action<>'OPS_EXPLAIN' then
        new.ops_stamp:=null;
    elsif tg_op='INSERT' or (to_jsonb(new)-'ops_stamp') is distinct from (to_jsonb(old)-'ops_stamp') then
        new.ops_stamp:=gen_random_uuid();
    else
        new.ops_stamp:=old.ops_stamp;
    end if;
    return new;
end $$;
create trigger zzz_rotate_ops_stamp before insert or update on feature_grant
    for each row execute function rotate_ops_stamp();

-- 运维仅按预先划定的实例与整窗读取，不允许调用方自行切片。
create table task_ops_window (
    ops_stamp uuid not null,
    project integer not null,
    tenant_ref varchar(128) not null,
    subject_ref varchar(128) not null,
    app varchar(128) not null,
    action varchar(32) not null default 'OPS_EXPLAIN' check(action='OPS_EXPLAIN'),
    node varchar(128) not null,
    start_at bigint not null check(start_at>=0),
    end_at bigint not null check(end_at>start_at and end_at-start_at<=86400 and end_at<=253402300799),
    receipt uuid primary key,
    valid_until timestamptz not null check(isfinite(valid_until)),
    unique(ops_stamp,project,tenant_ref,subject_ref,app,node,start_at,end_at),
    foreign key(project,tenant_ref,subject_ref,app,action)
      references feature_grant(project,tenant_ref,subject_ref,app,action) on delete cascade
);
comment on table task_ops_window is '受限运维诊断整窗授权，功能授权变化即失效';
comment on column task_ops_window.ops_stamp is '受理时指定的运维功能授权代际';
comment on column task_ops_window.project is '项目';
comment on column task_ops_window.tenant_ref is '授权时租户';
comment on column task_ops_window.subject_ref is '获准运维登录';
comment on column task_ops_window.app is '业务应用';
comment on column task_ops_window.action is '仅限运维诊断';
comment on column task_ops_window.node is '网关节点';
comment on column task_ops_window.start_at is '开始秒，含';
comment on column task_ops_window.end_at is '截止秒，不含';
comment on column task_ops_window.receipt is '权限方复核号';
comment on column task_ops_window.valid_until is '提前失效时刻，不含';
