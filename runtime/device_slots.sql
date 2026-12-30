-- 与模型登记库同事务，按冻结的设备池及部署版本准入。没有独立清退凭据就不归还资源。
begin;
set local search_path=model_registry,pg_catalog;
create table device_pool(
    pool uuid primary key,
    generation bigint not null check(generation>0),
    slots integer not null check(slots>0),
    interactive integer not null check(interactive between 0 and slots),
    token_limit bigint not null check(token_limit>0),
    interactive_tokens bigint not null check(interactive_tokens between 0 and token_limit),
    draining boolean not null default true,
    observer name not null,
    healthy_until timestamptz not null check(isfinite(healthy_until)),
    seq bigint not null default 0
);
comment on table device_pool is '独立设备池经实测冻结的并发和令牌容量';
comment on column device_pool.pool is '物理池编号';
comment on column device_pool.generation is '容量和设备集合版本';
comment on column device_pool.slots is '最大活动操作数';
comment on column device_pool.interactive is '交互专用槽位下限';
comment on column device_pool.token_limit is '全池在途令牌上限';
comment on column device_pool.interactive_tokens is '保留给交互操作的令牌数';
comment on column device_pool.draining is '排空期间禁止新派发';
comment on column device_pool.observer is '独立资源清退登录';
comment on column device_pool.healthy_until is '全部设备就绪、显存和心跳证据最早截止，过期停止新申请';
comment on column device_pool.seq is '准入事务串行序号';
create table device_access(
    pool uuid references device_pool,
    project bigint,
    purpose text,
    priority text check(priority in ('INTERACTIVE','BATCH')),
    primary key(pool,project,purpose,priority),
    foreign key(project,purpose) references registry_scope
);
comment on table device_access is '调度方单独授予目标池和优先级';
comment on column device_access.pool is '物理池';
comment on column device_access.project is '项目';
comment on column device_access.purpose is '用途';
comment on column device_access.priority is '允许申请的服务级别';
create table device_slot(
    pool uuid not null references device_pool,
    generation bigint not null,
    project bigint not null,
    purpose text not null,
    candidate uuid not null,
    epoch bigint not null,
    intent uuid not null,
    priority text not null check(priority in ('INTERACTIVE','BATCH')),
    tokens bigint not null check(tokens>0),
    owner_login name not null,
    deadline timestamptz not null,
    closed uuid unique,
    primary key(project,purpose,intent),
    foreign key(project,purpose,candidate) references dependency
);
comment on table device_slot is '推理意图一次占用，跨池重投不得二次预留';
comment on column device_slot.pool is '物理池编号';
comment on column device_slot.generation is '首次批准的容量版本';
comment on column device_slot.project is '项目';
comment on column device_slot.purpose is '已授权用途';
comment on column device_slot.candidate is '不可变候选登记';
comment on column device_slot.epoch is '权利代际';
comment on column device_slot.intent is '业务意图编号';
comment on column device_slot.priority is '交互或后台';
comment on column device_slot.tokens is '本次最大令牌';
comment on column device_slot.owner_login is '原始检查方登录';
comment on column device_slot.deadline is '允许派发的截止时间';
comment on column device_slot.closed is '独立清退凭据';
create index live_slots on device_slot(pool) where closed is null;

-- 变更设备池必须先排空，在相同代际只能冻结或续采样。禁止直接提高额度或带旧占用重新开放。
create function check_pool_change() returns trigger language plpgsql security definer
set search_path=pg_catalog,model_registry,pg_temp as $$
begin
    if new.pool<>old.pool or new.generation<old.generation then raise exception 'POOL_GENERATION'; end if;
    if new.generation=old.generation then
        if (old.draining and not new.draining)
           or (new.slots,new.interactive,new.token_limit,new.interactive_tokens,new.observer)
           is distinct from (old.slots,old.interactive,old.token_limit,old.interactive_tokens,old.observer)
           then raise exception 'POOL_GENERATION'; end if;
    elsif not old.draining or new.generation<>old.generation+1
        or exists(select from device_slot where pool=old.pool and closed is null)
        or new.healthy_until<=clock_timestamp() then raise exception 'POOL_NOT_DRAINED';
    end if;
    return new;
end $$;
create trigger enforce_drain before update on device_pool
    for each row execute function check_pool_change();
revoke all on function check_pool_change() from public;

create function reserve_slot(target uuid,gen bigint,p bigint,u text,e bigint,n uuid,b text,
    op uuid,kind text,amount bigint,until_at timestamptz) returns text
language plpgsql security definer set search_path=pg_catalog,model_registry,pg_temp as $$
declare d device_pool; prior device_slot; active bigint; batch bigint; used numeric; background numeric;
begin
    if not available(p,u,e,n,'CANDIDATE',b) then return 'DENIED'; end if;
    select * into d from device_pool where pool=target for update;
    if not found or d.observer=session_user or not exists(
        select from device_access where pool=target and project=p and purpose=u and priority=kind) then return 'DENIED'; end if;
    select * into prior from device_slot where project=p and purpose=u and intent=op;
    if found then
        if (prior.pool,prior.generation,prior.candidate,prior.epoch,prior.priority,prior.tokens,prior.owner_login,prior.deadline)
            is distinct from (target,gen,n,e,kind,amount,session_user,until_at) then return 'CONFLICT'; end if;
        return 'LOOKUP_ONLY';
    end if;
    if d.draining or d.healthy_until<=clock_timestamp() or d.generation is distinct from gen or not exists(
        select from dependency where project=p and purpose=u and id=n and expires>=until_at
        and until_at>clock_timestamp()) then return 'DENIED'; end if;
    select count(*),count(*) filter(where priority='BATCH'),coalesce(sum(tokens),0),
        coalesce(sum(tokens) filter(where priority='BATCH'),0)
        into active,batch,used,background from device_slot where pool=target and closed is null;
    if active>=d.slots or used+amount>d.token_limit or
        (kind='BATCH' and (batch>=d.slots-d.interactive or background+amount>d.token_limit-d.interactive_tokens)) then return 'BUSY'; end if;
    update device_pool set seq=seq+1 where pool=target;
    insert into device_slot values(target,gen,p,u,n,e,op,kind,amount,session_user,until_at,null)
        on conflict(project,purpose,intent) do nothing;
    if not found then return 'CONFLICT'; end if;
    return 'RESERVED';
end $$;

create function release_slot(target uuid,p bigint,u text,op uuid,receipt uuid) returns boolean
language plpgsql security definer set search_path=pg_catalog,model_registry,pg_temp as $$
begin
    perform from device_pool where pool=target and observer=session_user for update;
    if not found or receipt is null then return false; end if;
    update device_slot set closed=receipt where pool=target and project=p and purpose=u and intent=op
         and owner_login<>session_user and (closed is null or closed=receipt);
    return found;
end $$;
revoke all on function reserve_slot(uuid,bigint,bigint,text,bigint,uuid,text,uuid,text,bigint,timestamptz),
    release_slot(uuid,bigint,text,uuid,uuid) from public;
commit;
