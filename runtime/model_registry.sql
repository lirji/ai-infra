-- 仅在隔离登记库初始化。数据表归独立登记账户，执行角色按职责授予函数，不授表写权。
begin;
create schema model_registry;
revoke all on schema model_registry from public;
set local search_path=model_registry,pg_catalog;

create table registry_scope(
    project bigint not null check(project>0),
    purpose text not null check(length(purpose) between 1 and 128),
    epoch bigint not null default 1 check(epoch>0),
    primary key(project,purpose)
);
comment on table registry_scope is '登记范围。变更串行化，撤销增加代际';
comment on column registry_scope.project is '业务项目';
comment on column registry_scope.purpose is '冻结用途';
comment on column registry_scope.epoch is '当前撤销水位';

create table registry_actor(
    project bigint not null,
    purpose text not null,
    actor name not null,
    duty text not null check(duty in ('RIGHT','BUILD','EVALUATION','CANDIDATE','CACHE','WITHDRAW','CHECK')),
    primary key(project,purpose,actor),
    foreign key(project,purpose) references registry_scope
);
comment on table registry_actor is '同一用途每个登记登录仅可承担一种职责';
comment on column registry_actor.project is '授权项目';
comment on column registry_actor.purpose is '授权用途';
comment on column registry_actor.actor is '数据库原始登录';
comment on column registry_actor.duty is '授予的单一职责';

create table dependency(
    project bigint not null,
    purpose text not null,
    id uuid not null,
    kind text not null check(kind in ('RIGHT','JOB','ARTIFACT','EVALUATION','CANDIDATE','CACHE')),
    parents uuid[] not null,
    binding text not null check(binding ~ '^[a-f0-9]{64}$'),
    expires timestamptz not null,
    issuer name not null,
    revoked uuid,
    primary key(project,purpose,id),
    foreign key(project,purpose) references registry_scope
);
comment on table dependency is '不可变登记节点。仅支持追加与永久撤销';
comment on column dependency.project is '所属项目';
comment on column dependency.purpose is '许可用途';
comment on column dependency.id is '不可变登记号';
comment on column dependency.kind is '许可、训练、制品、评估、候选或缓存';
comment on column dependency.parents is '冻结的直接依赖登记号';
comment on column dependency.binding is '完整许可或加载清单的规范摘要';
comment on column dependency.expires is '最迟有效时刻，不能超过祖先最早期限';
comment on column dependency.issuer is '独立登录账户';
comment on column dependency.revoked is '撤销事件号，非空永不复用';
create index dependency_parents on dependency using gin(parents);

-- 不向调用方开放通用写入。各职责由登记角色限定，登录角色使用 session_user。
create function register_node(p bigint,u text,e bigint,n uuid,k text,refs uuid[],b text,until_at timestamptz)
returns void language plpgsql security definer set search_path=pg_catalog,model_registry as $$
declare kinds text[]; actual bigint; earliest timestamptz; owner_match boolean;
begin
    select epoch into actual from registry_scope where project=p and purpose=u for update;
    if not exists(select from registry_actor where project=p and purpose=u and actor=session_user
                  and duty=case when k in ('JOB','ARTIFACT') then 'BUILD' else k end) then
        raise exception 'WRONG_DUTY';
    end if;
    if actual is null or actual is distinct from e or k is null or refs is null or cardinality(refs)>10000
       or until_at is null or until_at<=clock_timestamp() or not isfinite(until_at) then
        raise exception 'INVALID_SCOPE';
    end if;
    select coalesce(array_agg(kind order by kind),'{}'),min(expires),bool_or(issuer=session_user)
      into kinds,earliest,owner_match from dependency
     where project=p and purpose=u and id=any(refs) and revoked is null;
    if cardinality(kinds)<>cardinality(refs) or earliest<until_at or not (
        (k='RIGHT' and cardinality(refs)=0) or
        (k='JOB' and 'RIGHT'=any(kinds) and kinds <@ array['RIGHT','CANDIDATE']) or
        (k='ARTIFACT' and kinds=array['JOB']) or
        (k='EVALUATION' and kinds=array['ARTIFACT'] and not owner_match) or
        (k='CANDIDATE' and kinds=array['ARTIFACT','EVALUATION'] and not owner_match) or
        (k='CACHE' and kinds=array['CANDIDATE'])
    ) then raise exception 'INVALID_DEPENDENCY'; end if;
    -- 独立评测、候选与缓存都必须指向同一套物理加载依赖。评测明细由外部保管人按登记号封存。
    if k in ('EVALUATION','CANDIDATE','CACHE') and exists(
        select from dependency where project=p and purpose=u and id=any(refs)
          and (binding<>b or (kind='EVALUATION' and not (parents <@ refs)))
    ) then raise exception 'BINDING_MISMATCH'; end if;
    insert into dependency values(p,u,n,k,refs,b,until_at,session_user,null);
end $$;

-- 同一用途的撤回和追加共用锁，避免扫描完子图后又插入旧代依赖。
create function withdraw(p bigint,u text,n uuid,event_id uuid)
returns bigint language plpgsql security definer set search_path=pg_catalog,model_registry as $$
declare current_epoch bigint; original uuid;
begin
    select epoch into strict current_epoch from registry_scope where project=p and purpose=u for update;
    if not exists(select from registry_actor where project=p and purpose=u and actor=session_user and duty='WITHDRAW')
        then raise exception 'WRONG_DUTY'; end if;
    select revoked into strict original from dependency where project=p and purpose=u and id=n;
    if event_id is null then raise exception 'EVENT_REQUIRED'; end if;
    if original is not null then return current_epoch; end if;
    with recursive affected(id) as (
        select n union
        select d.id from dependency d join affected a on d.parents @> array[a.id]
         where d.project=p and d.purpose=u and d.revoked is null
    )
    update dependency set revoked=event_id where project=p and purpose=u and id in (select id from affected);
    update registry_scope set epoch=epoch+1 where project=p and purpose=u returning epoch into current_epoch;
    return current_epoch;
end $$;

-- 持有共享锁直至同事务内的加载登记或检查点提交。禁止用一次成功跨事务复用。
create function available(p bigint,u text,e bigint,n uuid,k text,b text)
returns boolean language plpgsql security definer set search_path=pg_catalog,model_registry as $$
begin
    perform from registry_scope where project=p and purpose=u and epoch=e for share;
    if not found or not exists(select from registry_actor where project=p and purpose=u and actor=session_user
                                 and duty='CHECK') then return false; end if;
    return exists(select from dependency where project=p and purpose=u and id=n and kind=k
        and binding=b and revoked is null and expires>clock_timestamp());
end $$;
revoke all on all functions in schema model_registry from public;
commit;
