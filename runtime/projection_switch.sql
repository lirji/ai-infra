-- 单独的读路由控制库。来源封口者更新 head，双侧证明由两个独立数据库观察登录登记。
begin;
create schema projection_guard;
revoke all on schema projection_guard from public;
set local search_path=projection_guard,pg_catalog;
create table head(
    scope uuid primary key,
    generation bigint not null default 1 check(generation>0),
    active text not null default 'A' check(active in ('A','B')),
    batch bigint not null check(batch>0),
    binding text not null check(binding ~ '^[a-f0-9]{64}$'),
    cut text not null check(cut ~ '^[a-f0-9]{64}$'),
    reader_a name not null,
    reader_b name not null check(reader_a<>reader_b),
    approver name not null check(approver not in (reader_a,reader_b))
);
comment on table head is '权威范围到活动读库的单一映射';
comment on column head.scope is '服务端解析的项目租户应用范围';
comment on column head.generation is '游标绑定的读代际';
comment on column head.active is '当前读取侧';
comment on column head.batch is '最新连续封口批次';
comment on column head.binding is '两库构建修订、授权策略及删除屏障的冻结摘要';
comment on column head.cut is '本批来源向量及封口凭据摘要';
comment on column head.reader_a is '原库独立观察登录';
comment on column head.reader_b is '新库独立观察登录';
comment on column head.approver is '独立切换审批登录';

create table proof(
    scope uuid references head,
    generation bigint not null,
    batch bigint not null,
    binding text not null,
    cut text not null,
    observer name not null,
    result text not null check(result ~ '^[a-f0-9]{64}$'),
    expires timestamptz not null,
    primary key(scope,generation,batch,observer)
);
comment on table proof is '按批次固定观察结果，差异不得覆盖';
comment on column proof.scope is '授权范围';
comment on column proof.generation is '观察时代际';
comment on column proof.batch is '原始封口批次';
comment on column proof.binding is '构建与授权冻结摘要';
comment on column proof.cut is '来源封口摘要';
comment on column proof.observer is '实际观察登录';
comment on column proof.result is '全量逐键摘要和可见性正反例的组合摘要';
comment on column proof.expires is '凭据有效截止';
create function observe(s uuid,g bigint,b bigint,pin text,c text,d text,deadline timestamptz)
returns boolean language plpgsql security definer set search_path=pg_catalog,projection_guard,pg_temp as $$
begin
    perform from head where scope=s and generation=g and batch=b and binding=pin and cut=c
       and session_user in (reader_a,reader_b) for share;
    if not found or deadline<=clock_timestamp() or not isfinite(deadline) then return false; end if;
    insert into proof values(s,g,b,pin,c,session_user,d,deadline) on conflict do nothing;
    return exists(select from proof where scope=s and generation=g and batch=b and observer=session_user
        and result=d and binding=pin and cut=c and expires=deadline);
end $$;
create table change_log(
    command uuid primary key,
    scope uuid references head,
    previous bigint not null,
    target text not null,
    binding text not null,
    cut text not null,
    actor name not null,
    unique(scope,previous)
);
comment on table change_log is '同事务切读凭据，待各实例按代际消费';
comment on column change_log.command is '独立批准的命令号';
comment on column change_log.scope is '授权范围';
comment on column change_log.previous is '被替换的代际';
comment on column change_log.target is '新活动侧';
comment on column change_log.binding is '批准时构建和权限摘要';
comment on column change_log.cut is '批准的最终封口';
comment on column change_log.actor is '切读审批登录';
create function switch_read(s uuid,g bigint,destination text,pin text,c text,cmd uuid)
returns bigint language plpgsql security definer set search_path=pg_catalog,projection_guard,pg_temp as $$
declare h head;
begin
    select * into h from head where scope=s and approver=session_user for update;
    if not found then return null; end if;
    if exists(select from change_log where command=cmd and scope=s and previous=g and target=destination
        and binding=pin and cut=c and actor=session_user) then return g+1; end if;
    if (h.generation,h.binding,h.cut) is distinct from (g,pin,c)
        or destination is distinct from (case h.active when 'A' then 'B' else 'A' end) then return null; end if;
    -- 两端必须在相邻且不同的封口下逐批一致，回退也不得跳过当前删除屏障。
    if (select count(distinct a.cut) from proof a join proof b using(scope,generation,batch,binding,cut,result)
        where a.scope=s and a.generation=g and a.binding=pin and a.observer=h.reader_a and b.observer=h.reader_b
        and least(a.expires,b.expires)>clock_timestamp()
        and (a.batch=h.batch-1 or (a.batch=h.batch and a.cut=c)))<>2 then return null; end if;
    insert into change_log values(cmd,s,g,destination,pin,c,session_user);
    update head set generation=g+1,active=destination where scope=s and generation=g;
    return g+1;
end $$;
revoke all on all functions in schema projection_guard from public;
commit;
