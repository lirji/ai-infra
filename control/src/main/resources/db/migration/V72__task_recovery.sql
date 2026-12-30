-- 在独立空库装载业务表之前登记。水位和摘要必须由备份以外的可信源提供。
create table task_recovery (
    recovery_id uuid primary key,
    project integer not null references project(id),
    tenant_ref varchar(128) not null check(tenant_ref<>''),
    app varchar(128) not null check(app<>''),
    image_revision bigint not null check(image_revision>=0),
    control_revision bigint not null check(control_revision>=image_revision),
    image_digest text not null check(image_digest ~ '^[a-f0-9]{64}$'),
    manifest_digest text not null check(manifest_digest ~ '^[a-f0-9]{64}$'),
    valid_until timestamptz not null check(isfinite(valid_until)),
    state text not null default 'ISOLATED' check(state in ('ISOLATED','SYNCHRONIZED','VERIFIED')),
    registered_by text not null default session_user,
    synced_by text,
    verified_by text,
    verified_at timestamptz,
    evidence_ref varchar(128),
    unique(project,tenant_ref,app)
);
comment on table task_recovery is '单次空库回灌隔离，控制信息禁止随业务备份还原';
comment on column task_recovery.recovery_id is '独立恢复批次';
comment on column task_recovery.project is '待恢复项目';
comment on column task_recovery.tenant_ref is '目标租户';
comment on column task_recovery.app is '待恢复应用';
comment on column task_recovery.image_revision is '镜像对应的删除清单水位';
comment on column task_recovery.control_revision is '独立确认的当前删除清单水位';
comment on column task_recovery.image_digest is '备份时独立保管的工单事实与投影摘要';
comment on column task_recovery.manifest_digest is '独立登记的完整清单规范 jsonb 文本 SHA256';
comment on column task_recovery.valid_until is '本次独立确认的放行截止时间';
comment on column task_recovery.state is '隔离、完成同步或完成独立复查';
comment on column task_recovery.registered_by is '登记身份';
comment on column task_recovery.synced_by is '同步身份';
comment on column task_recovery.verified_by is '复查身份';
comment on column task_recovery.verified_at is '复查完成时间';
comment on column task_recovery.evidence_ref is '独立恢复验收凭据';

-- 固定时区及排序，将逐行摘要分桶后聚合，避免把所有步骤正文拼入一个值。
create function task_image_digest(p integer, tenant_id text, application text) returns text
language sql stable security invoker set search_path=pg_catalog,public,pg_temp set timezone='UTC' as $$
    with scope as materialized (
        select * from task_identity where project=p and tenant_ref=tenant_id and app=application
    ), facts(kind,body) as (
        select 'identity',to_jsonb(t) from scope t
        union all select 'snapshot',to_jsonb(s) from task_value_snapshot s
            where s.project=p and s.tenant_ref=tenant_id and s.app=application
        union all select 'timeline',to_jsonb(v) from task_timeline v join scope t on v.project=t.project and v.task_id=t.id
        union all select 'step',to_jsonb(v) from step_event v join scope t on v.project=t.project and v.task_id=t.id
        union all select 'request',to_jsonb(v) from task_request_link v join scope t on v.project=t.project and v.task_id=t.id
        union all select 'delivery',to_jsonb(v) from task_delivery_link v join scope t on v.project=t.project and v.task_id=t.id
        union all select 'seal',to_jsonb(v) from task_projection_seal v join scope t on v.project=t.project and v.task_id=t.id
    ), rowsums as (
        select sha256(convert_to(kind || body::text,'UTF8')) h from facts
    ), buckets as (
        select get_byte(h,0) bucket,sha256(string_agg(h,''::bytea order by h)) hsum
        from rowsums group by 1
    )
    select encode(sha256(coalesce(string_agg(hsum,''::bytea order by bucket),''::bytea)),'hex') from buckets;
$$;
revoke execute on function task_image_digest(integer,text,text) from public;
comment on function task_image_digest(integer,text,text) is '同版库工单归属、费用快照、时间线、事件、请求、送达及投影封存摘要';

create view task_isolation as
select project,tenant_ref,app from task_recovery where state<>'VERIFIED';

create or replace view visible_task_identity as
select t.* from task_identity t where not exists(
    select 1 from task_block b where (b.project,b.tenant_ref,b.app,b.task_ref)=(t.project,t.tenant_ref,t.app,t.task_ref)
) and not exists(select 1 from task_isolation r
    where (r.project,r.tenant_ref,r.app)=(t.project,t.tenant_ref,t.app));

create view task_live_grant as
select g.* from feature_grant g where not exists(select 1 from task_recovery r
    where (r.project,r.tenant_ref,r.app)=(g.project,g.tenant_ref,g.app)
    and (r.state<>'VERIFIED' or g.created_at<=r.verified_at));

-- 锁顺序与导入一致。拒绝缺项、异域、错代以及与库内永久阻断冲突的清单。
create function sync_task_recovery(batch uuid, manifest jsonb) returns text
language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare r task_recovery%rowtype; item jsonb;
begin
    select * into strict r from task_recovery where recovery_id=batch for update;
    perform id from project where id=r.project and tenant=r.tenant_ref for no key update;
    if not found or r.valid_until<=clock_timestamp() or r.state='VERIFIED'
       or encode(sha256(convert_to(manifest::text,'UTF8')),'hex') is distinct from r.manifest_digest
       or manifest - 'blocks' is distinct from jsonb_build_object('project',r.project,'tenant',r.tenant_ref,
          'app',r.app,'revision',r.control_revision)
       or jsonb_typeof(manifest->'blocks') is distinct from 'array' then
        raise exception 'RECOVERY_MANIFEST';
    end if;
    if r.state='SYNCHRONIZED' then return r.state; end if;
    for item in select value from jsonb_array_elements(manifest->'blocks') loop
        if jsonb_typeof(item->'task') is distinct from 'string' or (item->>'revision')::bigint>r.control_revision
           or item is distinct from jsonb_build_object('task',item->>'task','request',(item->>'request')::uuid,
             'revision',(item->>'revision')::bigint) then raise exception 'RECOVERY_ITEM'; end if;
        perform block_task(r.project,r.tenant_ref,r.app,item->>'task',(item->>'request')::uuid,(item->>'revision')::bigint);
    end loop;
    if (select count(*) from task_block where project=r.project and tenant_ref=r.tenant_ref and app=r.app)
       <>jsonb_array_length(manifest->'blocks') or
       (select count(distinct value->>'task') from jsonb_array_elements(manifest->'blocks'))
       <>jsonb_array_length(manifest->'blocks') then raise exception 'RECOVERY_COVERAGE'; end if;
    -- 恢复库不继承任何旧授权，包括具有未来时间戳的异常行。
    delete from feature_grant where project=r.project and tenant_ref=r.tenant_ref and app=r.app;
    update task_recovery set state='SYNCHRONIZED',synced_by=session_user where recovery_id=batch;
    return 'SYNCHRONIZED';
end;
$$;
revoke execute on function sync_task_recovery(uuid,jsonb) from public;
comment on function sync_task_recovery(uuid,jsonb) is '按独立清单重建永久阻断并清理镜像授权';

-- 同一事务内试读，任一正反样本不符时回滚放行状态。权限需在复查提交后单独签发。
create function verify_task_recovery(batch uuid, denied text, allowed text, evidence text) returns text
language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare r task_recovery%rowtype;
begin
    select * into strict r from task_recovery where recovery_id=batch for update;
    perform id from project where id=r.project and tenant=r.tenant_ref for no key update;
    if not found or r.state<>'SYNCHRONIZED' or r.valid_until<=clock_timestamp()
       or session_user in (r.registered_by,r.synced_by) or nullif(trim(evidence),'') is null
       or exists(select 1 from feature_grant where project=r.project and tenant_ref=r.tenant_ref and app=r.app)
       then raise exception 'RECOVERY_DENIED'; end if;
    if task_image_digest(r.project,r.tenant_ref,r.app) is distinct from r.image_digest
        then raise exception 'RECOVERY_IMAGE'; end if;
    if r.valid_until<=clock_timestamp() then raise exception 'RECOVERY_DENIED'; end if;
    update task_recovery set state='VERIFIED',verified_at=clock_timestamp(),verified_by=session_user,
       evidence_ref=evidence where recovery_id=batch;
    if not exists(select 1 from task_identity t join task_block b using(project,tenant_ref,app,task_ref)
        where t.project=r.project and t.tenant_ref=r.tenant_ref and t.app=r.app and t.task_ref=denied)
       or exists(select 1 from visible_task_identity t join task_block b using(project,tenant_ref,app,task_ref)
        where t.project=r.project and t.tenant_ref=r.tenant_ref and t.app=r.app)
       or not exists(select 1 from visible_task_identity t join task_timeline l on l.project=t.project and l.task_id=t.id
        where t.project=r.project and t.tenant_ref=r.tenant_ref and t.app=r.app and t.task_ref=allowed)
       then raise exception 'RECOVERY_PROBE'; end if;
    return 'VERIFIED';
end;
$$;
revoke execute on function verify_task_recovery(uuid,text,text,text) from public;
comment on function verify_task_recovery(uuid,text,text,text) is '由独立登录验证已删除和可用工单样本，失败继续隔离';
