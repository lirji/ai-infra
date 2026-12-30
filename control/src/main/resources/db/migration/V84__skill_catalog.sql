-- 只登记受信构建的只读技能。切换版本须独立验证和审批，旧版停用后不能复活。
create table skill_version(
    code text not null check(code ~ '^[a-z][a-z0-9-]{1,63}$'), revision integer not null check(revision>0),
    artifact text not null check(artifact ~ '^[0-9a-f]{64}$'), schema_digest text not null check(schema_digest ~ '^[0-9a-f]{64}$'),
    state text not null default 'DRAFT' check(state in ('DRAFT','VERIFIED','APPROVED','DISABLED')),
    author name not null default session_user, verifier name, approver name, primary key(code,revision)
);
create unique index skill_live on skill_version(code) where state='APPROVED';
create function guard_skill_version() returns trigger language plpgsql as $$
begin
    if tg_op='INSERT' then
        new.author:=session_user; new.verifier:=null; new.approver:=null;
        if new.state='DRAFT' then return new; end if;
    elsif tg_op='UPDATE' and (old.code,old.revision,old.artifact,old.schema_digest,old.author,old.verifier,old.approver)
            is not distinct from (new.code,new.revision,new.artifact,new.schema_digest,new.author,new.verifier,new.approver) then
        if new.state='DISABLED' and old.state<>'DISABLED' then return new; end if;
        if old.state='DRAFT' and new.state='VERIFIED' and session_user<>old.author then
            new.verifier:=session_user; return new;
        end if;
        if old.state='VERIFIED' and new.state='APPROVED' and session_user not in (old.author,old.verifier) then
            new.approver:=session_user; return new;
        end if;
    end if;
    raise exception 'SKILL_TRANSITION';
end $$;
create trigger skill_lifecycle before insert or update or delete on skill_version for each row execute function guard_skill_version();

create table skill_binding(
    id uuid primary key, project integer not null, task_id uuid not null, actor text not null, purpose text not null check(length(purpose) between 1 and 128),
    scope_ref text not null check(length(scope_ref) between 1 and 128), code text not null, revision integer not null,
    input_ref uuid not null, input_digest text not null check(input_digest ~ '^[a-f0-9]{64}$'),
    grant_revision bigint not null, grant_created timestamptz not null, generation bigint not null,
    enabled boolean not null default true, expires timestamptz not null check(isfinite(expires)),
    foreign key(project,task_id) references task_identity(project,id),
    foreign key(code,revision) references skill_version
);
create index skill_actor on skill_binding(project,actor,task_id) where enabled;
create function guard_skill_binding() returns trigger language plpgsql as $$
begin
    if tg_op='UPDATE' and old.enabled and not new.enabled and (to_jsonb(old)-'enabled')=(to_jsonb(new)-'enabled')
        then return new; end if;
    raise exception 'SKILL_REBIND';
end $$;
create trigger skill_disable before update or delete on skill_binding for each row execute function guard_skill_binding();

create table skill_run(
    id uuid primary key default gen_random_uuid(),binding uuid not null references skill_binding,
    project int not null,actor text not null,idem uuid not null,queued timestamptz not null default clock_timestamp(),
    lease uuid unique,worker name,lease_until timestamptz,attempts integer not null default 0 check(attempts between 0 and 3),
    status text not null default 'QUEUED' check(status in ('QUEUED','RUNNING','PASS','REVIEW','INVALID','FAILED')),
    finding_count integer check(finding_count>=0), truncated boolean, result_digest text check(result_digest ~ '^[a-f0-9]{64}$'),
    unique(project,actor,idem),check((status='RUNNING')=(lease is not null))
);
create index skill_queue on skill_run(project,queued) where status in ('QUEUED','RUNNING');

create view available_skill as
select b.*,t.tenant_ref,t.app,t.task_ref,v.artifact,v.schema_digest,least(b.expires,g.valid_until) valid_until
from skill_binding b join skill_version v using(code,revision)
join visible_task_identity t on t.project=b.project and t.id=b.task_id
join project p on p.id=t.project and p.tenant=t.tenant_ref
join task_live_grant g on g.project=b.project and g.tenant_ref=t.tenant_ref and g.app=t.app
    and g.subject_ref=b.actor and g.action='TASK_READ' and g.revision=b.grant_revision and g.created_at=b.grant_created
join execution_switch e on e.channel='ANALYSIS' and e.enabled and e.generation=b.generation
where v.state='APPROVED' and b.enabled and least(g.valid_until,b.expires)>clock_timestamp();

-- 任一授权层发生改变，不再签发运行凭证。数据库不向浏览器返回实际原件路径或业务输入。
create function skill_ticket(j uuid,t uuid,acquire boolean) returns jsonb language plpgsql
security definer set search_path=pg_catalog,public,pg_temp as $$
declare r skill_run; b available_skill;
begin
    select * into r from skill_run where id=j for update;
    if not found or t is null then return null; end if;
    -- 先等待并发撤权提交，再在新语句快照核对所有依赖；锁只保留到当前短事务结束。
    perform 1 from project where id=r.project for share;
    select * into b from available_skill where id=r.binding and actor=r.actor and project=r.project for share;
    if not found then return null; end if;
    if acquire then
        if r.attempts>=3 or not (r.status='QUEUED' or (r.status='RUNNING' and r.lease_until<=clock_timestamp()))
            then return null; end if;
        update skill_run set status='RUNNING',lease=t,worker=session_user,attempts=attempts+1,
            lease_until=least(b.valid_until,clock_timestamp()+interval '30 seconds') where id=j returning * into r;
    end if;
    if r.status<>'RUNNING' or r.worker<>session_user or r.lease<>t or r.lease_until<=clock_timestamp()
        then return null; end if;
    return jsonb_build_object('code',b.code,'revision',b.revision,'effect','READ','artifact',b.artifact,
        'schema',b.schema_digest,'project',b.project,'app',b.app,'subject',b.actor,'purpose',b.purpose,
        'scope',b.scope_ref,'taskRef',b.task_ref,'inputDigest',b.input_digest,'inputRef',b.input_ref,
        'enabled',true,'state','APPROVED','expires',floor(extract(epoch from r.lease_until))::bigint);
end $$;

create function finish_skill(j uuid,t uuid,outcome text,n integer,cut boolean,h text) returns boolean
language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
begin
    if outcome not in ('PASS','REVIEW','INVALID','FAILED') or n is null or n<0 or cut is null
       or cut<>(n>100) or (outcome='REVIEW')<>(n>0) or h is null then return false; end if;
    if skill_ticket(j,t,false) is null then return false; end if;
    update skill_run set status=outcome,finding_count=n,truncated=cut,result_digest=h,lease=null
      where id=j and lease=t and lease_until>clock_timestamp();
    return found;
end $$;
revoke all on function skill_ticket(uuid,uuid,boolean),finish_skill(uuid,uuid,text,integer,boolean,text) from public;
comment on table skill_version is '本地只读技能构建与审批';
comment on column skill_version.code is '技能编号';
comment on column skill_version.revision is '构建版本';
comment on column skill_version.artifact is '代码及运行依赖摘要';
comment on column skill_version.schema_digest is '入参定义摘要';
comment on column skill_version.state is '生命周期';
comment on column skill_version.author is '登记登录';
comment on column skill_version.verifier is '独立验证登录';
comment on column skill_version.approver is '独立审批登录';
comment on table skill_binding is '固定任务导出、用途与授权的技能绑定';
comment on column skill_binding.id is '绑定号';
comment on column skill_binding.project is '项目';
comment on column skill_binding.task_id is '工单号';
comment on column skill_binding.actor is '登录主体';
comment on column skill_binding.purpose is '批准用途';
comment on column skill_binding.scope_ref is '授权范围引用';
comment on column skill_binding.code is '技能号';
comment on column skill_binding.revision is '技能修订';
comment on column skill_binding.input_ref is '受控导出引用';
comment on column skill_binding.input_digest is '导出摘要';
comment on column skill_binding.grant_revision is '原授权修订';
comment on column skill_binding.grant_created is '原授权创建时刻';
comment on column skill_binding.generation is '分析通道代际';
comment on column skill_binding.enabled is '是否仍允许使用';
comment on column skill_binding.expires is '登记期限';
comment on table skill_run is '只保留摘要和发现数量的只读技能作业';
comment on column skill_run.id is '作业号';
comment on column skill_run.binding is '冻结绑定';
comment on column skill_run.project is '项目';
comment on column skill_run.actor is '发起登录';
comment on column skill_run.idem is '请求幂等号';
comment on column skill_run.queued is '入队时间';
comment on column skill_run.lease is '单次租约';
comment on column skill_run.worker is '领取登录';
comment on column skill_run.lease_until is '租约到期';
comment on column skill_run.attempts is '领取次数';
comment on column skill_run.status is '运行或终态';
comment on column skill_run.finding_count is '发现总数';
comment on column skill_run.truncated is '是否超过明细上限';
comment on column skill_run.result_digest is '受控结果摘要';
