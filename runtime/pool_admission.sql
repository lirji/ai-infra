-- 由部署控制器登记滚动副本。实例心跳或超时不构成数据库连接已释放的证据。
begin;
create schema pool_guard;
revoke all on schema pool_guard from public;
set local search_path=pool_guard,pg_catalog;
create table plan(
    db_ref uuid primary key,
    revision bigint not null check(revision>0),
    capacity integer not null check(capacity>0),
    reserved integer not null check(reserved>0),
    limits integer[] not null,
    check(limits[1]::bigint+limits[2]+limits[3]+limits[4]+limits[5]+reserved<=capacity),
    controller name not null,
    observer name not null check(observer<>controller),
    valid_until timestamptz not null,
    check(array_dims(limits) is not distinct from '[1:5]' and array_position(limits,null) is null and 0<all(limits))
);
comment on table plan is '每个物理库经容量复核后冻结的登录上限';
comment on column plan.db_ref is '物理库标识';
comment on column plan.revision is '计划版本';
comment on column plan.capacity is '物理库实测连接上限';
comment on column plan.reserved is '管理、故障和其他登录预留';
comment on column plan.limits is '按在线、查单、导入、修复、分析顺序的限额';
comment on column plan.controller is '部署登记登录';
comment on column plan.observer is '独立核销登录';
comment on column plan.valid_until is '新副本准入截止';
create table instance(
    db_ref uuid not null references plan,
    boot uuid not null,
    revision bigint not null,
    demand integer[] not null,
    closed_receipt uuid unique,
    primary key(db_ref,boot)
);
comment on table instance is '每次启动独占一笔连接预算，关闭后保留原号';
comment on column instance.db_ref is '物理库标识';
comment on column instance.boot is '本次启动编号';
comment on column instance.revision is '登记时计划版本';
comment on column instance.demand is '该副本五池上限';
comment on column instance.closed_receipt is '独立观察到实际连接清零的凭据';
create index active_instances on instance(db_ref) where closed_receipt is null;

create function admit(db uuid,rev bigint,id uuid,requested integer[]) returns boolean
language plpgsql security definer set search_path=pg_catalog,pool_guard,pg_temp as $$
declare p plan; old instance;
begin
    select * into p from plan where db_ref=db and controller=session_user and revision=rev for update;
    if not found or p.valid_until<=clock_timestamp() or id is null
       or array_dims(requested) is distinct from '[1:5]' or array_position(requested,null) is not null
       or not (0<all(requested)) then return false; end if;
    select * into old from instance where db_ref=db and boot=id;
    if found then return old.closed_receipt is null and old.revision=rev and old.demand=requested; end if;
    -- 旧版和失联实例继续占用，按各角色独立求和。更新父行使旧快照事务发生冲突。
    for i in 1..5 loop
        if (select coalesce(sum(demand[i]),0) from instance where db_ref=db and closed_receipt is null)
           +requested[i]>p.limits[i] then return false; end if;
    end loop;
    update plan set revision=revision where db_ref=db;
    insert into instance values(db,id,rev,requested,null);
    return true;
end $$;
create function close_instance(db uuid,id uuid,receipt uuid) returns boolean
language plpgsql security definer set search_path=pg_catalog,pool_guard,pg_temp as $$
begin
    perform from plan where db_ref=db and observer=session_user for update;
    if not found or receipt is null then return false; end if;
    update instance set closed_receipt=receipt where db_ref=db and boot=id
        and (closed_receipt is null or closed_receipt=receipt);
    return found;
end $$;
revoke all on all functions in schema pool_guard from public;
commit;
