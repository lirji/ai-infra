-- 评测登记绑定执行时的完整应用授权集合，审批在原发布权限上再取交集。
alter table feature_grant add column impact_stamp uuid;
comment on column feature_grant.impact_stamp is '评测或审批的授权代际，原键重授必须更换';
update feature_grant set impact_stamp=gen_random_uuid() where action in ('EVAL_RUN','REVIEW');
create unique index impact_grant_stamp on feature_grant(impact_stamp) where impact_stamp is not null;
create function rotate_impact_stamp() returns trigger language plpgsql as $$
begin
    if new.action not in ('EVAL_RUN','REVIEW') then
        new.impact_stamp:=null;
    elsif tg_op='INSERT' or (to_jsonb(new)-'impact_stamp') is distinct from (to_jsonb(old)-'impact_stamp') then
        new.impact_stamp:=gen_random_uuid();
    else
        new.impact_stamp:=old.impact_stamp;
    end if;
    return new;
end $$;
create trigger zzzz_rotate_impact_stamp before insert or update on feature_grant
    for each row execute function rotate_impact_stamp();

alter table impact_trial add column run_stamps uuid[] check(cardinality(run_stamps) between 1 and 256);
alter table impact_vote add column review_stamps uuid[];
comment on column impact_trial.run_stamps is '评测来源登记的全部应用执行授权代际，历史未绑定材料须重跑';
comment on column impact_vote.review_stamps is '本人在全部评测应用上的审批授权集合，重授不继承旧票';

create view impact_authority as
select g.project,g.tenant_ref,g.subject_ref,g.app,g.action,f.impact_stamp,m.person_ref,m.org_revision
from task_live_grant g join feature_grant f using(project,tenant_ref,subject_ref,app,action)
join impact_voter m using(project,tenant_ref,subject_ref)
join project p on p.id=g.project and p.tenant=g.tenant_ref
where g.valid_until>clock_timestamp() and f.org_revision=m.org_revision and f.impact_stamp is not null;

-- 不能靠缺少某个应用的授权缩小分母。任一执行者或作者使用另一账号也不能参与本次审批。
create view impact_review_scope as
select t.trial,r.subject_ref,r.person_ref,r.org_revision,array_agg(r.impact_stamp order by r.app) review_stamps
from impact_trial t join impact_authority e on e.project=t.project and e.action='EVAL_RUN'
    and e.impact_stamp=any(t.run_stamps)
join impact_authority r on (r.project,r.tenant_ref,r.app)=(e.project,e.tenant_ref,e.app)
    and r.action='REVIEW' and r.person_ref<>e.person_ref and r.person_ref<>t.author_ref
group by t.trial,r.subject_ref,r.person_ref,r.org_revision
having count(distinct e.app)=cardinality(t.run_stamps);
comment on view impact_authority is '仅当前身份修订及有效功能授权可用于试验';
comment on view impact_review_scope is '排除作者与运行人的跨应用独立审批范围';
