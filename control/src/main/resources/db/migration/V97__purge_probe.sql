-- 仅新封口且已显式启用的范围要求逐仓反查。政策退出不能降级在办请求。
create table task_probe_policy(
    project integer references project(id),
    tenant_ref text,
    app text,
    max_age_seconds integer not null check(max_age_seconds between 1 and 86400),
    primary key(project,tenant_ref,app)
);
comment on table task_probe_policy is '按应用批准的逐对象反查有效时长，默认不启用';
comment on column task_probe_policy.project is '授权项目';
comment on column task_probe_policy.tenant_ref is '授权租户';
comment on column task_probe_policy.app is '授权应用';
comment on column task_probe_policy.max_age_seconds is '结案时允许的最大反查年龄，秒';

alter table task_purge_inventory add column probe_age integer;
comment on column task_purge_inventory.probe_age is '封口时冻结的反查有效秒数，空为旧协议';
create function freeze_probe_policy() returns trigger language plpgsql security definer
set search_path=pg_catalog,public,pg_temp as $$
begin
    select p.max_age_seconds into new.probe_age from task_block b
      join task_probe_policy p using(project,tenant_ref,app)
     where b.request_id=new.request_id for share of p;
    return new;
end $$;
create trigger freeze_probe before insert on task_purge_inventory
    for each row execute function freeze_probe_policy();

create table task_purge_probe(
    proof uuid primary key,
    receipt_id uuid not null references task_purge_receipt,
    observed_at timestamptz not null,
    absent boolean not null,
    observer name not null default session_user,
    unique(receipt_id,observed_at)
);
comment on table task_purge_probe is '独立反查原键、别名及派生查询的逐处置凭据记录';
comment on column task_purge_probe.proof is '外部反查证据唯一号';
comment on column task_purge_probe.receipt_id is '绑定原处置记录及其仓、对象和修订';
comment on column task_purge_probe.observed_at is '独立实际反查时间';
comment on column task_purge_probe.absent is '全部获准查询均已不可见';
comment on column task_purge_probe.observer is '独立反查登录';

-- 与结案共用阻断行锁。拒绝同人自证和旧观测覆盖较新的复现记录。
create function guard_purge_probe() returns trigger language plpgsql security definer
set search_path=pg_catalog,public,pg_temp as $$
declare req uuid; deadline timestamptz;
begin
    if tg_op<>'INSERT' then raise exception 'PROBE_IMMUTABLE'; end if;
    select b.request_id,g.valid_until into req,deadline from task_purge_receipt r
        join task_block b on b.request_id=r.request_id
        join project p on p.id=b.project and p.tenant=b.tenant_ref
        join task_purge_inventory i on i.request_id=b.request_id
        join task_purge_grant g on (g.project,g.tenant_ref,g.app)=(b.project,b.tenant_ref,b.app)
    where r.receipt_id=new.receipt_id and i.probe_age is not null and g.actor=session_user and g.duty='VERIFY'
      and session_user not in (i.sealed_by,r.recorded_by) and r.disposition='PURGED'
      and purge_source_matches(r,session_user::text) and new.observed_at>=r.recorded_at
    for update of b for share of p,g;
    if not found or deadline<=clock_timestamp() or new.observed_at>clock_timestamp()
       or exists(select from task_purge_review where request_id=req)
       or exists(select from task_purge_probe where receipt_id=new.receipt_id and observed_at>=new.observed_at)
    then raise exception 'PROBE_DENIED'; end if;
    -- 写同一行，避免可重复读下较早快照漏看刚提交的反查或结案。
    update task_purge_inventory set probe_age=probe_age where request_id=req;
    new.observer:=session_user;
    return new;
end $$;
create trigger check_purge_probe before insert or update or delete on task_purge_probe
    for each row execute function guard_purge_probe();

create function require_purge_probe() returns trigger language plpgsql as $$
declare seconds integer;
begin
    select probe_age into strict seconds from task_purge_inventory where request_id=new.request_id for update;
    if seconds is not null and exists(
        select from task_purge_receipt r left join lateral (
            select * from task_purge_probe p where p.receipt_id=r.receipt_id order by observed_at desc limit 1
        ) last_probe on true
        where r.request_id=new.request_id and r.disposition='PURGED'
          and (last_probe.absent is not true or last_probe.observer<>session_user
               or last_probe.observed_at<=clock_timestamp()-make_interval(secs=>seconds))
    ) then raise exception 'PURGE_RECHECK'; end if;
    if seconds is not null then
        update task_purge_inventory set probe_age=probe_age where request_id=new.request_id;
    end if;
    return new;
end $$;
create trigger verify_purge_targets before insert on task_purge_review
    for each row execute function require_purge_probe();
