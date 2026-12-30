-- 存储方独立直写见证，登记方不能仅凭自行提供的引用核销。
create table task_purge_issuer (
    project integer not null references project(id),
    tenant_ref text not null,
    app text not null,
    store text not null,
    owner_ref text not null,
    actor name not null,
    valid_until timestamptz not null check(isfinite(valid_until)),
    primary key(project,tenant_ref,app,store,owner_ref,actor)
);
comment on table task_purge_issuer is '可为指定应用及存储所有者签发处置凭据的独立数据库登录';
comment on column task_purge_issuer.project is '项目';
comment on column task_purge_issuer.tenant_ref is '授权租户';
comment on column task_purge_issuer.app is '授权应用';
comment on column task_purge_issuer.store is '存储类型';
comment on column task_purge_issuer.owner_ref is '存储所有者';
comment on column task_purge_issuer.actor is '存储服务登录';
comment on column task_purge_issuer.valid_until is '签发权限上界，不含';

create table task_purge_source (
    receipt_id uuid primary key,
    request_id uuid not null references task_purge_inventory(request_id),
    store varchar(64) not null,
    object_ref varchar(128) not null,
    object_revision bigint not null,
    disposition text not null check(disposition in ('PURGED','RESTRICTED_PENDING_EXPIRY')),
    evidence_ref varchar(128) not null check(length(btrim(evidence_ref))>0),
    recheck_at timestamptz,
    issuer name not null default session_user,
    issued_at timestamptz not null default clock_timestamp(),
    check((disposition='RESTRICTED_PENDING_EXPIRY')=(recheck_at is not null))
);
comment on table task_purge_source is '由源存储独立提交的原始处置证明，只追加';
comment on column task_purge_source.receipt_id is '存储全局凭据号';
comment on column task_purge_source.request_id is '永久阻断指令';
comment on column task_purge_source.store is '存储类型';
comment on column task_purge_source.object_ref is '对象标识';
comment on column task_purge_source.object_revision is '处置时对象版本';
comment on column task_purge_source.disposition is '清除或限制保留';
comment on column task_purge_source.evidence_ref is '源存储归档的取证引用';
comment on column task_purge_source.recheck_at is '保留复查上界';
comment on column task_purge_source.issuer is '实际提交登录';
comment on column task_purge_source.issued_at is '本库接收时刻';

create function guard_purge_source() returns trigger language plpgsql security definer
set search_path=pg_catalog,public,pg_temp as $$
begin
    if tg_op<>'INSERT' then raise exception 'PURGE_SOURCE_IMMUTABLE'; end if;
    perform 1 from task_block b
      join project p on p.id=b.project and p.tenant=b.tenant_ref
      join task_purge_inventory i on i.request_id=b.request_id
      join task_derivation d using(project,tenant_ref,app,task_ref)
      join task_purge_issuer a using(project,tenant_ref,app,store,owner_ref)
      where b.request_id=new.request_id and (d.store,d.object_ref,d.object_revision)=
        (new.store,new.object_ref,new.object_revision)
        and a.actor=session_user and a.valid_until>clock_timestamp() and i.sealed_by<>session_user
      for share of a,b,p;
    if not found then raise exception 'PURGE_ISSUER'; end if;
    new.issuer:=session_user;
    new.issued_at:=clock_timestamp();
    return new;
end $$;
create trigger guard_purge_source before insert or update or delete on task_purge_source
    for each row execute function guard_purge_source();

-- 同一存储凭据不得换任务、换处置结果、换截止时间或由登记方自证。
create function purge_source_matches(r task_purge_receipt,reviewer text) returns boolean language sql stable as $$
    select exists(select 1 from task_purge_source s
        where (s.receipt_id,s.request_id,s.store,s.object_ref,s.object_revision,s.disposition,s.evidence_ref)=
              (r.receipt_id,r.request_id,r.store,r.object_ref,r.object_revision,r.disposition,r.evidence_ref)
          and s.recheck_at is not distinct from r.recheck_at
          and s.issuer<>r.recorded_by and s.issuer<>reviewer)
$$;
create function require_purge_source() returns trigger language plpgsql as $$
begin
    if tg_table_name='task_purge_receipt' then
        if not purge_source_matches(new,session_user::text) then raise exception 'PURGE_SOURCE'; end if;
    elsif exists(select 1 from task_purge_receipt r where r.request_id=new.request_id
                 and not purge_source_matches(r,session_user::text)) then
        raise exception 'PURGE_SOURCE';
    end if;
    return new;
end $$;
create trigger require_purge_source before insert on task_purge_receipt
    for each row execute function require_purge_source();
create trigger verify_purge_source before insert on task_purge_review
    for each row execute function require_purge_source();
revoke execute on function guard_purge_source() from public;
revoke execute on function require_purge_source() from public;
revoke execute on function purge_source_matches(task_purge_receipt,text) from public;
