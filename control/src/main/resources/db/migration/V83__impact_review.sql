-- 项目发布影响所有应用。登记后历史入口也必须提供双人审批，停用只冻结，不能降级为未登记。
create table impact_scope (
    project integer primary key references project,
    tenant_ref text not null,
    generation bigint not null check(generation>0),
    scope_digest text not null check(scope_digest ~ '^[a-f0-9]{64}$'),
    enabled boolean not null default true
);
comment on table impact_scope is '项目全体应用和授权知识视图的独立发布登记';
comment on column impact_scope.project is '项目号';
comment on column impact_scope.tenant_ref is '登记租户';
comment on column impact_scope.generation is '每次变更递增的登记代际';
comment on column impact_scope.scope_digest is '应用、知识、授权和外部配置清单摘要';
comment on column impact_scope.enabled is '关闭时禁止审批与人工发布';
create function fence_impact_scope() returns trigger language plpgsql as $$
begin
    if tg_op='DELETE' or (tg_op='UPDATE' and (new.project<>old.project or new.generation<=old.generation))
        then raise exception 'IMPACT_GENERATION'; end if;
    perform 1 from project where id=new.project and tenant=new.tenant_ref for no key update;
    if not found then raise exception 'IMPACT_TENANT'; end if;
    return new;
end $$;
create trigger impact_generation before insert or update or delete on impact_scope for each row execute function fence_impact_scope();

-- 仅由评测域受限登记方写入。保留逐题匿名对照，不存题干、原文及真实答案。
create table impact_trial (
    trial uuid primary key,
    project integer not null references impact_scope,
    generation bigint not null,
    scope_digest text not null check(scope_digest ~ '^[a-f0-9]{64}$'),
    kind text not null check(kind in ('MODEL','PROMPT')),
    author_ref text not null check(author_ref<>''),
    route_revision bigint not null,
    prompt_version integer not null,
    policy_version integer not null,
    target_digest text not null check(target_digest ~ '^[a-f0-9]{64}$'),
    percent integer not null check(percent between 1 and 100),
    evaluation text not null check(evaluation ~ '^[a-f0-9]{64}$'),
    expected_cases integer not null check(expected_cases between 2 and 10000),
    cases jsonb not null check(jsonb_typeof(cases)='object' and octet_length(cases::text)<=4194304),
    complete boolean not null,
    expires bigint not null
);
comment on table impact_trial is '独立评测域提交的项目发布候选及双侧回放结果';
comment on column impact_trial.trial is '不可复用的评测编号';
comment on column impact_trial.project is '项目号';
comment on column impact_trial.generation is '登记代际';
comment on column impact_trial.scope_digest is '冻结的范围指纹';
comment on column impact_trial.kind is '发布对象类别';
comment on column impact_trial.author_ref is '作者自然人标识';
comment on column impact_trial.route_revision is '路由父版本';
comment on column impact_trial.prompt_version is '提示词父版本';
comment on column impact_trial.policy_version is '配置版本';
comment on column impact_trial.target_digest is '规范化发布内容或部署号摘要';
comment on column impact_trial.percent is '评审的放量比例';
comment on column impact_trial.evaluation is '已复核双侧运行、真值与评测清单摘要';
comment on column impact_trial.expected_cases is '完整应测题量';
comment on column impact_trial.cases is '以别名为键的两侧回执与逐题结论';
comment on column impact_trial.complete is '索引完整且业务与统计评审通过';
comment on column impact_trial.expires is '票据失效时间，UTC 秒';
create table impact_vote (
    trial uuid not null references impact_trial,
    person_ref text not null,
    subject_ref text not null,
    org_revision bigint not null,
    fingerprint text not null,
    approved boolean not null,
    recorded_at timestamptz not null default clock_timestamp(),
    primary key(trial,person_ref),
    unique(trial,subject_ref)
);
comment on table impact_vote is '按当前组织身份登记的独立审批，任一否决阻断该次试验';
comment on column impact_vote.trial is '评测编号';
comment on column impact_vote.person_ref is '自然人去重键';
comment on column impact_vote.subject_ref is '登录主体';
comment on column impact_vote.org_revision is '投票时组织修订';
comment on column impact_vote.fingerprint is '票据完整内容摘要';
comment on column impact_vote.approved is '同意或否决';
comment on column impact_vote.recorded_at is '服务端登记时间';
create table impact_consumption (
    trial uuid primary key references impact_trial,
    fingerprint text not null,
    publisher text not null,
    recorded_at timestamptz not null default clock_timestamp()
);
comment on table impact_consumption is '随发布事务一次核销的影响评审';
comment on column impact_consumption.trial is '评测编号';
comment on column impact_consumption.fingerprint is '核销时材料摘要';
comment on column impact_consumption.publisher is '实际发布账号';
comment on column impact_consumption.recorded_at is '发布事务核销时间';

-- 生效性逐次重新计算，单侧、空集、仅覆盖变化题、重复使用一份结果均不放行。
create view current_impact as
select t.*,s.tenant_ref,encode(sha256(convert_to(to_jsonb(t)::text,'UTF8')),'hex') fingerprint
from impact_trial t join impact_scope s using(project,generation,scope_digest)
join project p on p.id=t.project and p.tenant=s.tenant_ref and p.revision=t.route_revision
join routing_policy r on r.project=p.id and r.version=t.policy_version
where s.enabled and t.complete and t.expires>extract(epoch from clock_timestamp())
  and t.prompt_version=coalesce((select max(version) from prompt_revision where project=t.project),0)
  and not exists(select from impact_consumption c where c.trial=t.trial)
  and (select count(*)=t.expected_cases and count(distinct v->>'base')=t.expected_cases
        and count(distinct v->>'candidate')=t.expected_cases
        and bool_and(coalesce(k<>'' and v->>'base' ~ '^[a-f0-9]{64}$' and v->>'candidate' ~ '^[a-f0-9]{64}$'
           and v->>'base'<>v->>'candidate' and v->'writes'='0'::jsonb
           and v->>'verdict' in ('EXPECTED_CHANGE','UNCHANGED'),false))
        and bool_or(v->>'verdict'='EXPECTED_CHANGE') and bool_or(v->>'verdict'='UNCHANGED')
       from jsonb_each(t.cases) a(k,v));
comment on view current_impact is '仅供受限审批事务读取的当前完整回放材料';

create view impact_voter as
select m.* from task_membership m
where m.active and m.valid_until>clock_timestamp() and not exists(
    select from task_membership n where n.project=m.project and n.tenant_ref=m.tenant_ref
    and n.subject_ref=m.subject_ref and n.org_revision>m.org_revision);
comment on view impact_voter is '组织最新修订有效的自然人，发布时另验其当前项目权限';

create index impact_model_history on impact_trial(project,route_revision) where kind='MODEL';
-- 已登记材料只允许提前失效，防止撤回后再还原内容而复活旧审批。
create function retire_impact_trial() returns trigger language plpgsql as $$
begin
    if tg_op='DELETE' or new.expires>=old.expires
        or (to_jsonb(new)-'expires')<>(to_jsonb(old)-'expires') then raise exception 'IMPACT_IMMUTABLE'; end if;
    return new;
end $$;
create trigger retire_trial before update or delete on impact_trial for each row execute function retire_impact_trial();
