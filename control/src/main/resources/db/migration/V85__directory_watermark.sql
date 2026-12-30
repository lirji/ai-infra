-- 完整快照仍可按 V77 接入。首次接收有序增量后，该主体永久要求连续修订。
create table task_directory_head (
    project integer not null references project(id),
    tenant_ref varchar(128) not null,
    subject_ref varchar(128) not null,
    through_revision bigint not null check(through_revision>=0),
    highest_revision bigint not null check(highest_revision>=through_revision),
    primary key(project,tenant_ref,subject_ref)
);
comment on table task_directory_head is '组织目录增量消费位点，出现缺口时按主体拒绝授权';
comment on column task_directory_head.project is '目录所属项目';
comment on column task_directory_head.tenant_ref is '项目绑定的租户';
comment on column task_directory_head.subject_ref is '租户内可信登录映射';
comment on column task_directory_head.through_revision is '已连续收到的最后组织修订，零表示尚无首条';
comment on column task_directory_head.highest_revision is '已收到的最高组织修订，不能以此代替连续水位';

-- 即使旧导入器继续提交完整快照，已切换的主体仍须逐号补齐。
create function advance_task_directory() returns trigger language plpgsql security definer
set search_path=pg_catalog,public,pg_temp as $$
declare h task_directory_head%rowtype; frontier bigint;
begin
    select * into h from task_directory_head
     where project=new.project and tenant_ref=new.tenant_ref and subject_ref=new.subject_ref for update;
    if not found then return new; end if;
    if new.org_revision<=h.through_revision then raise exception 'MEMBERSHIP_STALE'; end if;
    frontier:=h.through_revision;
    -- 仅当第一个空洞填平才扫描后缀，原始通知不用排序重投。
    if new.org_revision=frontier+1 then
        select coalesce(max(rev),frontier) into frontier from (
            select org_revision rev,row_number() over(order by org_revision) n from task_membership
             where project=h.project and tenant_ref=h.tenant_ref and subject_ref=h.subject_ref
               and org_revision>h.through_revision
        ) suffix where rev-h.through_revision=n;
    end if;
    update task_directory_head set through_revision=frontier,
        highest_revision=greatest(highest_revision,new.org_revision)
     where project=h.project and tenant_ref=h.tenant_ref and subject_ref=h.subject_ref;
    if h.through_revision=h.highest_revision and new.org_revision>frontier then
        insert into event_outbox(project,topic,reference) values(new.project,'TASK_DIRECTORY_GAP',new.notification::text);
    elsif h.through_revision<h.highest_revision and frontier=h.highest_revision then
        insert into event_outbox(project,topic,reference) values(new.project,'TASK_DIRECTORY_READY',new.notification::text);
    end if;
    return new;
end $$;
create trigger advance_task_directory after insert on task_membership
    for each row execute function advance_task_directory();

create function receive_task_membership(p integer, tenant_id text, login_ref text, revision bigint, person text,
    membership text, department text, enabled boolean, expiration timestamptz, ticket uuid)
returns bigint language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare prior task_membership%rowtype;
begin
    -- 与旧同步、付费准入按相同顺序锁定，首条增量以前一完整快照为锚。
    perform id from project where id=p and tenant=tenant_id for no key update;
    if not found then raise exception 'MEMBERSHIP_SCOPE'; end if;
    insert into task_directory_head
        select p,tenant_id,login_ref,coalesce(max(org_revision),0),coalesce(max(org_revision),0)
          from task_membership where project=p and tenant_ref=tenant_id and subject_ref=login_ref
        on conflict do nothing;
    select * into prior from task_membership where notification=ticket;
    if found then
        if (prior.project,prior.tenant_ref,prior.subject_ref,prior.org_revision,prior.person_ref,prior.member_ref,
            prior.department_ref,prior.active,prior.valid_until)
          is distinct from (p,tenant_id,login_ref,revision,person,membership,department,enabled,expiration)
        then raise exception 'MEMBERSHIP_CONFLICT'; end if;
    else
        if exists(select from task_membership where project=p and tenant_ref=tenant_id
                  and subject_ref=login_ref and org_revision=revision) then raise exception 'MEMBERSHIP_CONFLICT'; end if;
        insert into task_membership(project,tenant_ref,subject_ref,org_revision,person_ref,member_ref,
            department_ref,active,valid_until,notification)
        values(p,tenant_id,login_ref,revision,person,membership,department,enabled,expiration,ticket);
        insert into event_outbox(project,topic,reference) values(p,'TASK_MEMBERSHIP_CHANGED',ticket::text);
    end if;
    return (select through_revision from task_directory_head where project=p and tenant_ref=tenant_id
            and subject_ref=login_ref);
end $$;
revoke execute on function receive_task_membership(integer,text,text,bigint,text,text,text,boolean,timestamptz,uuid) from public;
comment on function receive_task_membership(integer,text,text,bigint,text,text,text,boolean,timestamptz,uuid)
    is '受限同步方提交目录增量，乱序先封禁，精确重投只返回连续水位';

-- 不能在空洞期间预先给未来修订发权限，再靠补齐事件自动生效。
create function check_directory_binding() returns trigger language plpgsql security definer
set search_path=pg_catalog,public,pg_temp as $$
declare h task_directory_head%rowtype;
begin
    select * into h from task_directory_head where project=new.project
      and tenant_ref=new.tenant_ref and subject_ref=new.subject_ref for share;
    if found and (h.through_revision<>h.highest_revision or new.org_revision is distinct from h.through_revision
       or not exists(select from task_membership where project=h.project and tenant_ref=h.tenant_ref
          and subject_ref=h.subject_ref and org_revision=h.through_revision and active and valid_until>clock_timestamp()))
    then raise exception 'MEMBERSHIP_NOT_CURRENT'; end if;
    return new;
end $$;
create trigger check_directory_binding before insert or update of org_revision,project,tenant_ref,subject_ref on feature_grant
    for each row execute function check_directory_binding();

create or replace view impact_voter as
select m.* from task_membership m
where m.active and m.valid_until>clock_timestamp() and not exists(
    select from task_membership n where n.project=m.project and n.tenant_ref=m.tenant_ref
    and n.subject_ref=m.subject_ref and n.org_revision>m.org_revision)
and not exists(select from task_directory_head h where h.project=m.project and h.tenant_ref=m.tenant_ref
    and h.subject_ref=m.subject_ref and h.through_revision<>h.highest_revision);

-- 已登记目录的主体必须命中当前有效身份。未登记的历史项目继续使用原先的授权和恢复约束。
create or replace view task_live_grant as
select g.project,g.tenant_ref,g.subject_ref,g.app,g.action,
    least(g.valid_until,(select m.valid_until from task_membership m
        where (m.project,m.tenant_ref,m.subject_ref,m.org_revision)=
              (g.project,g.tenant_ref,g.subject_ref,g.org_revision))) valid_until,
    g.revision,g.created_at
from feature_grant g
where not exists(select 1 from task_recovery r
    where (r.project,r.tenant_ref,r.app)=(g.project,g.tenant_ref,g.app)
    and (r.state<>'VERIFIED' or g.created_at<=r.verified_at))
and ((g.org_revision is null and not exists(select from task_membership m where
     (m.project,m.tenant_ref,m.subject_ref)=(g.project,g.tenant_ref,g.subject_ref)))
    or exists(select from impact_voter m where (m.project,m.tenant_ref,m.subject_ref,m.org_revision)=
              (g.project,g.tenant_ref,g.subject_ref,g.org_revision)));
