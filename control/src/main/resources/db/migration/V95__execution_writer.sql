-- 仅授权一组活动写入身份。工作租约 epoch 与执行服务换代相互独立，旧票缺少绑定时只能核销。
create table execution_writer (
    project integer not null references project(id),
    tenant_ref varchar(128) not null,
    app varchar(128) not null,
    action text not null check(action in ('SKILL_RUN','EVAL_RUN')),
    worker name not null,
    worker_oid oid not null,
    generation bigint not null check(generation>0),
    valid_until timestamptz not null check(isfinite(valid_until)),
    primary key(project,tenant_ref,app,action)
);
comment on table execution_writer is '按应用与付费动作限定可生效的执行登录和写入代际';
comment on column execution_writer.project is '项目';
comment on column execution_writer.tenant_ref is '授权租户';
comment on column execution_writer.app is '应用';
comment on column execution_writer.action is '执行动作';
comment on column execution_writer.worker is '专用执行登录';
comment on column execution_writer.worker_oid is '本库登录对象，禁止同名重建沿用';
comment on column execution_writer.generation is '严格递增的写入授权代际';
comment on column execution_writer.valid_until is '写入失效上界，含停写时刻';
alter table execution_permit add column writer_generation bigint;
comment on column execution_permit.writer_generation is '独立批准方指定的执行服务代际，旧票为空不得新写';

create function advance_execution_writer() returns trigger language plpgsql as $$
begin
    if tg_op='DELETE' then raise exception 'WRITER_HISTORY'; end if;
    if tg_op='UPDATE' and ((old.project,old.tenant_ref,old.app,old.action) is distinct from
        (new.project,new.tenant_ref,new.app,new.action) or new.generation<=old.generation)
        then raise exception 'WRITER_GENERATION'; end if;
    select oid into new.worker_oid from pg_catalog.pg_roles where rolname=new.worker and rolcanlogin;
    if not found then raise exception 'WRITER_LOGIN'; end if;
    return new;
end $$;
create trigger advance_execution_writer before insert or update or delete on execution_writer
    for each row execute function advance_execution_writer();

-- 放行和后续摘要提交均锁住当前写权；在途请求结算不经此门，以免漏账。
create function require_execution_writer() returns trigger language plpgsql security definer
set search_path=pg_catalog,public,pg_temp as $$
declare permit execution_permit; deadline timestamptz;
begin
    if tg_table_name='execution_permit' then
        permit:=new;
    else
        select * into strict permit from execution_permit where project=new.project and tenant_ref=new.tenant_ref
            and intent=new.intent and attempt=new.attempt;
    end if;
    select w.valid_until into deadline from execution_writer w
      where (w.project,w.tenant_ref,w.app,w.action,w.generation)=
            (permit.project,permit.tenant_ref,permit.app,permit.action,permit.writer_generation)
        and w.worker::text=permit.worker and (tg_op='INSERT' or permit.worker=session_user)
        and w.worker_oid=(select oid from pg_catalog.pg_roles where rolname=w.worker and rolcanlogin) for share;
    if not found or least(deadline,permit.lease_until)<=clock_timestamp() then
        raise exception 'WRITER_STALE';
    end if;
    return new;
end $$;
create trigger require_writer_on_issue before insert on execution_permit
    for each row execute function require_execution_writer();
create trigger require_execution_writer before update of admitted_at on execution_permit
    for each row when(old.admitted_at is null and new.admitted_at is not null) execute function require_execution_writer();
create trigger require_context_writer before update of result_digest on context_child
    for each row when(old.result_digest is null and new.result_digest is not null) execute function require_execution_writer();
revoke execute on function require_execution_writer() from public;
