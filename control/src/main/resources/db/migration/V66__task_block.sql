-- 独立保管的删除指令先行阻断，恢复时需先导入最新指令。存储隔离不等于物理删除。
create table task_block (
    project integer not null references project(id),
    tenant_ref varchar(128) not null,
    app varchar(128) not null,
    task_ref varchar(128) not null,
    request_id uuid not null unique,
    source_revision bigint not null check(source_revision>0),
    blocked_at timestamptz not null default clock_timestamp(),
    primary key(project,tenant_ref,app,task_ref)
);
comment on table task_block is '受限的永久工单读取和再导入阻断清单';
comment on column task_block.project is '来源项目';
comment on column task_block.tenant_ref is '删除范围所属租户';
comment on column task_block.app is '应用范围';
comment on column task_block.task_ref is '来源工单稳定引用，可早于首次导入';
comment on column task_block.request_id is '独立删除指令编号';
comment on column task_block.source_revision is '原始指令来源修订';
comment on column task_block.blocked_at is '平台接收时间';

create view visible_task_identity as
select t.* from task_identity t where not exists(
    select 1 from task_block b where (b.project,b.tenant_ref,b.app,b.task_ref)=(t.project,t.tenant_ref,t.app,t.task_ref)
);
comment on view visible_task_identity is '排除永久阻断记录，调用方仍须校验功能授权';

-- 与导入、核查和人工决定共用项目锁，指令只可幂等重投，不能以较新修订解除阻断。
create function block_task(p integer, tenant_id text, application text, task text, request uuid, revision bigint)
returns uuid language plpgsql security invoker set search_path=pg_catalog,public as $$
declare receipt uuid;
begin
    perform id from project where id=p and tenant=tenant_id for no key update;
    if not found or application='' or task='' then
        raise exception 'TASK_BLOCK_SCOPE_INVALID';
    end if;
    insert into task_block(project,tenant_ref,app,task_ref,request_id,source_revision)
      values(p,tenant_id,application,task,request,revision)
      on conflict(project,tenant_ref,app,task_ref) do nothing;
    select request_id into strict receipt from task_block
      where project=p and tenant_ref=tenant_id and app=application and task_ref=task
        and request_id=request and source_revision=revision;
    return receipt;
end;
$$;
revoke execute on function block_task(integer,text,text,text,uuid,bigint) from public;
comment on function block_task(integer,text,text,text,uuid,bigint) is '受限作业按已审批指令永久隔离单个工单，返回原指令编号';
