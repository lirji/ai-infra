-- 一个登录既要有工单读取许可，也要有执行许可。旧绑定没有第二项的审定依据，保留原件但不派发。
alter table feature_grant add column skill_stamp uuid;
comment on column feature_grant.skill_stamp is '技能依赖授权的独立代际，修改或重授后不可复用';
update feature_grant set skill_stamp=gen_random_uuid() where action in ('TASK_READ','SKILL_RUN');

create function rotate_skill_stamp() returns trigger language plpgsql as $$
begin
    -- 权限撤销后即使以相同修订号和创建时刻重建，也不能复活旧的导出或作业。
    if new.action not in ('TASK_READ','SKILL_RUN') then
        new.skill_stamp:=null;
    elsif tg_op='INSERT' or (to_jsonb(new)-'skill_stamp') is distinct from (to_jsonb(old)-'skill_stamp') then
        new.skill_stamp:=gen_random_uuid();
    else
        new.skill_stamp:=old.skill_stamp;
    end if;
    return new;
end $$;
create trigger z_rotate_skill_stamp before insert or update on feature_grant
    for each row execute function rotate_skill_stamp();

alter table skill_binding add column task_stamp uuid, add column run_stamp uuid;
comment on column skill_binding.task_stamp is '登记时有效的工单授权代际，旧记录为空不可用';
comment on column skill_binding.run_stamp is '登记时有效的技能执行授权代际，旧记录为空不可用';

-- 用同一可见工单限定项目、租户和应用，再按当前组织、恢复状态与两项授权取交集。
create view skill_permissions as
select t.project,t.id task_id,t.tenant_ref,t.app,t.task_ref,r.subject_ref actor,
       r.revision grant_revision,r.created_at grant_created,
       a.skill_stamp task_stamp,b.skill_stamp run_stamp,least(r.valid_until,s.valid_until) valid_until
from visible_task_identity t
join project p on p.id=t.project and p.tenant=t.tenant_ref
join task_live_grant r on r.project=t.project and r.tenant_ref=t.tenant_ref and r.app=t.app and r.action='TASK_READ'
join task_live_grant s on (s.project,s.tenant_ref,s.app,s.subject_ref)=(r.project,r.tenant_ref,r.app,r.subject_ref)
    and s.action='SKILL_RUN'
join feature_grant a on (a.project,a.tenant_ref,a.app,a.subject_ref,a.action)=(r.project,r.tenant_ref,r.app,r.subject_ref,r.action)
join feature_grant b on (b.project,b.tenant_ref,b.app,b.subject_ref,b.action)=(s.project,s.tenant_ref,s.app,s.subject_ref,s.action)
where least(r.valid_until,s.valid_until)>clock_timestamp();
comment on view skill_permissions is '只读技能的双重授权与实际有效期，供登记和执行复核';

create function bind_skill_permissions() returns trigger language plpgsql security definer
set search_path=pg_catalog,public,pg_temp as $$
begin
    select task_stamp,run_stamp into new.task_stamp,new.run_stamp from skill_permissions
        where project=new.project and task_id=new.task_id and actor=new.actor
        and grant_revision=new.grant_revision and grant_created=new.grant_created for share;
    if not found or new.task_stamp is null or new.run_stamp is null then
        raise exception 'SKILL_GRANT_REQUIRED';
    end if;
    return new;
end $$;
create trigger bind_skill_permissions before insert on skill_binding
    for each row execute function bind_skill_permissions();

-- 保留原视图列顺序，支持旧版控制面与执行器，无需向客户端暴露授权标识。
create or replace view available_skill as
select b.id,b.project,b.task_id,b.actor,b.purpose,b.scope_ref,b.code,b.revision,b.input_ref,b.input_digest,
       b.grant_revision,b.grant_created,b.generation,b.enabled,b.expires,
       g.tenant_ref,g.app,g.task_ref,v.artifact,v.schema_digest,least(b.expires,g.valid_until) valid_until
from skill_binding b join skill_version v using(code,revision)
join skill_permissions g on g.project=b.project and g.task_id=b.task_id and g.actor=b.actor
    and g.task_stamp=b.task_stamp and g.run_stamp=b.run_stamp
    and g.grant_revision=b.grant_revision and g.grant_created=b.grant_created
join execution_switch e on e.channel='ANALYSIS' and e.enabled and e.generation=b.generation
where v.state='APPROVED' and b.enabled and b.expires>clock_timestamp();
