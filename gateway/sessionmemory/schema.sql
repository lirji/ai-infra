-- 仅用于已认证的业务会话库。不能装入平台控制库，也不从网关共享密钥推导主体。
create table memory_scope(
    id uuid primary key,
    tenant text not null, app text not null, subject_ref text not null, business text not null, purpose text not null,
    authority bigint not null check(authority>0), through bigint not null default 0 check(through>=0),
    valid_until timestamptz not null, recall boolean not null default false,
    unique(tenant,app,subject_ref,business,purpose)
);
create table memory_item(
    scope_id uuid not null references memory_scope, item uuid not null, fact_key text not null,
    kind text not null check(kind in ('PREFERENCE','PERSONAL')), revision bigint not null default 1 check(revision>0),
    primary key(scope_id,item), unique(scope_id,kind,fact_key)
);
-- 只有通过来源核验和敏感字段筛查的内容引用才可登记。每次变更须用独立来源回执。
create table memory_source(
    scope_id uuid not null,item uuid not null, source_id uuid not null, protected_ref uuid not null,
    authority bigint not null, expires timestamptz not null, allowed boolean not null,
    primary key(scope_id,item,source_id), unique(scope_id,protected_ref),
    foreign key(scope_id,item) references memory_item
);
create table memory_version(
    scope_id uuid not null,item uuid not null, revision bigint not null,source_id uuid not null,
    state text not null check(state in ('PENDING','ACTIVE','SUPERSEDED','REVOKED')),
    consent uuid, changed timestamptz not null default clock_timestamp(),
    primary key(scope_id,item,revision), unique(scope_id,item,source_id),
    foreign key(scope_id,item,source_id) references memory_source,
    check(state<>'ACTIVE' or consent is not null)
);
create unique index memory_current on memory_version(scope_id,item) where state in ('PENDING','ACTIVE');
create table memory_command(
    scope_id uuid not null references memory_scope, command uuid not null, request_digest text not null,
    result jsonb not null, primary key(scope_id,command)
);
create table memory_tombstone(
    scope_id uuid not null, item uuid not null, through bigint not null, revision bigint not null,
    command uuid not null, removed timestamptz not null default clock_timestamp(),
    primary key(scope_id,item),unique(scope_id,through),
    foreign key(scope_id,item,revision) references memory_version
);
create table memory_copy(
    scope_id uuid not null references memory_scope, copy_id uuid not null, kind text not null
        check(kind in ('SUMMARY','VECTOR','CACHE','TASK')), expires timestamptz not null,
    primary key(scope_id,copy_id)
);
create table memory_dependency(
    scope_id uuid not null,copy_id uuid not null,item uuid not null,revision bigint not null,
    primary key(scope_id,copy_id,item), foreign key(scope_id,copy_id) references memory_copy,
    foreign key(scope_id,item,revision) references memory_version
);
create index memory_affected on memory_dependency(scope_id,item,revision);
create table memory_cleanup(
    scope_id uuid not null references memory_scope,kind text not null, object_id uuid not null,
    queued timestamptz not null default clock_timestamp(),receipt uuid unique,verified timestamptz,
    primary key(scope_id,kind,object_id),check((verified is null)=(receipt is null))
);
-- 派生内容的任一依赖失效即整份停用，清理与可见性分开处理。
create view memory_active as
select i.scope_id,i.item,i.revision,i.kind,i.fact_key,s.protected_ref,s.source_id,s.expires,v.changed
from memory_item i join memory_version v using(scope_id,item,revision)
join memory_source s using(scope_id,item,source_id) join memory_scope a on a.id=i.scope_id
where v.state='ACTIVE' and s.allowed and s.authority=a.authority and a.recall
  and least(s.expires,a.valid_until)>clock_timestamp()
  and not exists(select from memory_tombstone t where t.scope_id=i.scope_id and t.item=i.item);

-- 按范围串行。删除即使晚于并发纠正也覆盖当下所有版本。旧确认重投只能返回历史回执。
create function memory_apply(s uuid,k uuid,op text,i uuid,expected bigint,src uuid,authority_id bigint)
returns jsonb language plpgsql as $$
declare req text; old memory_command; current_version bigint; previous memory_version; answer jsonb; mark bigint;
begin
    select through into strict mark from memory_scope where id=s and authority=authority_id
        and valid_until>clock_timestamp() for update;
    req:=encode(sha256(convert_to(jsonb_build_array(op,i,expected,src,authority_id)::text,'UTF8')),'hex');
    select * into old from memory_command where scope_id=s and command=k;
    if found then
        if old.request_digest<>req then return null; end if;
        return old.result;
    end if;
    select revision into current_version from memory_item where scope_id=s and item=i for update;
    if not found or expected is null or expected<1 or expected>current_version or
        exists(select from memory_tombstone where scope_id=s and item=i) then return null; end if;
    select * into strict previous from memory_version where scope_id=s and item=i and revision=current_version;
    if op='DELETE' and src is null then
        update memory_scope set through=through+1 where id=s returning through into mark;
        insert into memory_tombstone(scope_id,item,through,revision,command) values(s,i,mark,current_version,k);
        update memory_version set state='REVOKED' where scope_id=s and item=i and revision=current_version;
        update memory_source set allowed=false where scope_id=s and item=i;
        insert into memory_cleanup(scope_id,kind,object_id)
            select s,'SOURCE',protected_ref from memory_source where scope_id=s and item=i on conflict do nothing;
        answer:=jsonb_build_object('state','REVOKED','revision',current_version,'through',mark);
    elsif op in ('CONFIRM','CORRECT') and expected=current_version and src is not null then
        perform 1 from memory_source where scope_id=s and item=i and source_id=src and allowed
            and authority=authority_id and expires>clock_timestamp() for share;
        if not found then return null; end if;
        if op='CONFIRM' and previous.state='PENDING' and previous.source_id=src then
            update memory_version set state='ACTIVE',consent=k,changed=clock_timestamp()
                where scope_id=s and item=i and revision=current_version;
        elsif op='CORRECT' and previous.state='ACTIVE' and not exists(
            select from memory_version where scope_id=s and item=i and source_id=src) then
            update memory_version set state='SUPERSEDED' where scope_id=s and item=i and revision=current_version;
            insert into memory_cleanup(scope_id,kind,object_id)
              select s,'SOURCE',protected_ref from memory_source where scope_id=s and item=i and source_id=previous.source_id
              on conflict do nothing;
            update memory_item set revision=revision+1 where scope_id=s and item=i returning revision into current_version;
            insert into memory_version(scope_id,item,revision,source_id,state,consent) values(s,i,current_version,src,'ACTIVE',k);
        else return null;
        end if;
        answer:=jsonb_build_object('state','ACTIVE','revision',current_version,'through',mark);
    else return null;
    end if;
    if op in ('CORRECT','DELETE') then
        insert into memory_cleanup(scope_id,kind,object_id)
          select s,c.kind,c.copy_id from memory_dependency d join memory_copy c using(scope_id,copy_id)
          where d.scope_id=s and d.item=i and d.revision<=previous.revision on conflict do nothing;
    end if;
    insert into memory_command values(s,k,req,answer);
    return answer;
end $$;
revoke all on function memory_apply(uuid,uuid,text,uuid,bigint,uuid,bigint) from public;
comment on table memory_scope is '可信主体与用途的授权范围';
comment on column memory_scope.id is '内部范围号';
comment on column memory_scope.tenant is '租户';
comment on column memory_scope.app is '应用';
comment on column memory_scope.subject_ref is '独立业务主体';
comment on column memory_scope.business is '业务范围';
comment on column memory_scope.purpose is '同意用途';
comment on column memory_scope.authority is '授权修订';
comment on column memory_scope.through is '已应用删除水位';
comment on column memory_scope.valid_until is '授权截止';
comment on column memory_scope.recall is '是否允许私有召回';
comment on table memory_item is '同主体范围唯一事实键';
comment on column memory_item.scope_id is '授权范围';
comment on column memory_item.item is '事实编号';
comment on column memory_item.fact_key is '规范事实键';
comment on column memory_item.kind is '事实类别';
comment on column memory_item.revision is '最新修订';
comment on table memory_source is '已筛查的受保护内容引用';
comment on column memory_source.scope_id is '授权范围';
comment on column memory_source.item is '事实编号';
comment on column memory_source.source_id is '来源回执';
comment on column memory_source.protected_ref is '受保护对象引用';
comment on column memory_source.authority is '来源授权修订';
comment on column memory_source.expires is '保存截止';
comment on column memory_source.allowed is '当前来源可用';
comment on table memory_version is '保留历史同意记录的修订';
comment on column memory_version.scope_id is '授权范围';
comment on column memory_version.item is '事实编号';
comment on column memory_version.revision is '事实修订';
comment on column memory_version.source_id is '来源回执';
comment on column memory_version.state is '事实状态';
comment on column memory_version.consent is '明确同意的命令号';
comment on column memory_version.changed is '变更时刻';
comment on table memory_command is '仅保存幂等请求摘要和结果状态';
comment on column memory_command.scope_id is '授权范围';
comment on column memory_command.command is '幂等号';
comment on column memory_command.request_digest is '操作指纹';
comment on column memory_command.result is '历史回执';
comment on table memory_tombstone is '独立于清理结果的永久删除屏障';
comment on column memory_tombstone.scope_id is '授权范围';
comment on column memory_tombstone.item is '事实编号';
comment on column memory_tombstone.through is '删除序号';
comment on column memory_tombstone.revision is '截至修订';
comment on column memory_tombstone.command is '撤回指令';
comment on column memory_tombstone.removed is '删除时刻';
comment on table memory_copy is '派生资料登记';
comment on column memory_copy.scope_id is '授权范围';
comment on column memory_copy.copy_id is '副本引用';
comment on column memory_copy.kind is '副本类型';
comment on column memory_copy.expires is '保留截止';
comment on table memory_dependency is '摘要等派生物的全量依赖版本';
comment on column memory_dependency.scope_id is '授权范围';
comment on column memory_dependency.copy_id is '副本引用';
comment on column memory_dependency.item is '事实编号';
comment on column memory_dependency.revision is '依赖修订';
comment on table memory_cleanup is '撤回后异步核销的受保护内容与副本';
comment on column memory_cleanup.scope_id is '授权范围';
comment on column memory_cleanup.kind is '对象类型';
comment on column memory_cleanup.object_id is '待清理引用';
comment on column memory_cleanup.queued is '阻断时刻';
comment on column memory_cleanup.receipt is '外部清理凭据';
comment on column memory_cleanup.verified is '独立核销时刻';

-- 即便冷库自报了最新水位，也要与独立控制源核对完整墓碑清单。
create function memory_deletions(s uuid) returns text language sql stable as $$
    select encode(sha256(convert_to(coalesce(string_agg(item::text||':'||revision::text||':'||through::text||':'||command::text,
        ',' order by through),''),'UTF8')),'hex') from memory_tombstone where scope_id=s
$$;

-- 清理执行人与独立复核人分别登记。核销不改变可见性，不删除墓碑。
alter table memory_cleanup add column executor name,add column verifier name,add column evidence uuid unique,
    add check((executor is null)=(evidence is null)),add check((verifier is null)=(verified is null)),
    add check(verifier is null or (executor is not null and verifier<>executor));
comment on column memory_cleanup.executor is '提供外部清理依据的独立登录';
comment on column memory_cleanup.verifier is '复查清理结果的另一登录';
comment on column memory_cleanup.evidence is '受控存储清理依据';
create function memory_clear(s uuid,k text,obj uuid,proof uuid,ack uuid) returns boolean
language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
begin
    if proof is null then return false; end if;
    if ack is null then
        update memory_cleanup set executor=session_user,evidence=proof where scope_id=s and kind=k and object_id=obj
            and (executor is null or (executor=session_user and evidence=proof));
    else
        update memory_cleanup set verifier=session_user,receipt=ack,verified=coalesce(verified,clock_timestamp())
            where scope_id=s and kind=k and object_id=obj and executor<>session_user and evidence=proof
              and (verifier is null or (verifier=session_user and receipt=ack));
    end if;
    return found;
end $$;
revoke all on function memory_clear(uuid,text,uuid,uuid,uuid) from public;

-- 派生登记与撤回共用范围锁，禁止在失效版本上晚挂新副本。
create function memory_link_guard() returns trigger language plpgsql as $$
begin
    perform 1 from memory_scope where id=new.scope_id for share;
    perform 1 from memory_active where scope_id=new.scope_id and item=new.item and revision=new.revision;
    if not found then raise exception 'MEMORY_INACTIVE'; end if;
    return new;
end $$;
create trigger memory_link_check before insert or update on memory_dependency
    for each row execute function memory_link_guard();

-- 由可信来源接入方在完成筛查后登记。首个来源保持待确认，后续候选不能自行覆盖。
create function memory_propose(s uuid,i uuid,key_ref text,type_code text,src uuid,obj uuid,rev bigint,until_at timestamptz)
returns boolean language plpgsql as $$
declare cap timestamptz;
begin
    select valid_until into cap from memory_scope where id=s and authority=rev and valid_until>clock_timestamp() for update;
    if not found or until_at is null or until_at<=clock_timestamp() or until_at>cap or key_ref !~ '^[a-z][a-z0-9_.-]{0,63}$'
        or exists(select from memory_tombstone where scope_id=s and item=i) then return false; end if;
    insert into memory_item(scope_id,item,fact_key,kind) values(s,i,key_ref,type_code) on conflict do nothing;
    perform 1 from memory_item where scope_id=s and item=i and fact_key=key_ref and kind=type_code;
    if not found then return false; end if;
    insert into memory_source values(s,i,src,obj,rev,until_at,true) on conflict do nothing;
    perform 1 from memory_source where scope_id=s and item=i and source_id=src and protected_ref=obj
        and authority=rev and expires=until_at and allowed;
    if not found then raise exception 'MEMORY_SOURCE_CONFLICT'; end if;
    insert into memory_version(scope_id,item,revision,source_id,state) values(s,i,1,src,'PENDING')
        on conflict(scope_id,item,revision) do nothing;
    return true;
end $$;
revoke all on function memory_propose(uuid,uuid,text,text,uuid,uuid,bigint,timestamptz) from public;

-- 应用按范围定期运行。过期和失权在读取时立即生效，清理延误不能扩大可见性。
create function memory_sweep(s uuid) returns integer language plpgsql as $$
declare count_sources integer; count_copies integer;
begin
    perform 1 from memory_scope where id=s for update;
    insert into memory_cleanup(scope_id,kind,object_id)
        select s,'SOURCE',r.protected_ref from memory_source r join memory_scope a on a.id=r.scope_id
        where r.scope_id=s and (not r.allowed or r.authority<>a.authority or least(r.expires,a.valid_until)<=clock_timestamp())
        on conflict do nothing;
    get diagnostics count_sources=row_count;
    update memory_source r set allowed=false where r.scope_id=s and r.allowed and exists(
        select from memory_cleanup q where q.scope_id=s and q.kind='SOURCE' and q.object_id=r.protected_ref);
    insert into memory_cleanup(scope_id,kind,object_id)
        select s,c.kind,c.copy_id from memory_copy c where c.scope_id=s and
        (c.expires<=clock_timestamp() or exists(
          select from memory_dependency d join memory_version v using(scope_id,item,revision)
          join memory_source r using(scope_id,item,source_id)
          where d.scope_id=s and d.copy_id=c.copy_id and (not r.allowed or v.state<>'ACTIVE')))
        on conflict do nothing;
    get diagnostics count_copies=row_count;
    return count_sources+count_copies;
end $$;
revoke all on function memory_sweep(uuid) from public;

-- 冷恢复必须独立核对纠错版本、来源、依赖边和核销状态，删除水位相同也可能丢失纠错。
-- 只在隔离恢复阶段使用，禁止把这些大范围扫描放入在线召回。
create function memory_restore_digest(s uuid) returns text language sql stable
set search_path=pg_catalog,public,pg_temp set timezone='UTC' as $$
    select encode(sha256(convert_to(jsonb_build_array(
        to_jsonb(a)-'recall',
        (select jsonb_agg(i order by item) from memory_item i where scope_id=s),
        (select jsonb_agg(v order by item,revision) from memory_version v where scope_id=s),
        (select jsonb_agg(r order by item,source_id) from memory_source r where scope_id=s),
        (select jsonb_agg(c order by copy_id) from memory_copy c where scope_id=s),
        (select jsonb_agg(d order by copy_id,item) from memory_dependency d where scope_id=s),
        (select jsonb_agg(t order by through) from memory_tombstone t where scope_id=s),
        (select jsonb_agg(q order by kind,object_id) from memory_cleanup q where scope_id=s),
        (select jsonb_agg(m order by command) from memory_command m where scope_id=s)
    )::text,'UTF8')),'hex') from memory_scope a where id=s
$$;

-- 仅独立恢复登录可执行，入口尚未开放。外部授权、连续删除记录和封存清单必须同时成立。
create function memory_restore_open(s uuid,auth bigint,watermark bigint,deletions text,manifest text)
returns boolean language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
begin
    perform from memory_scope where id=s and not recall and authority=auth and through=watermark for update;
    if not found then return false; end if;
    lock table memory_item,memory_version,memory_source,memory_copy,memory_dependency,
               memory_tombstone,memory_cleanup,memory_command in share mode;
    if memory_deletions(s) is distinct from deletions or memory_restore_digest(s) is distinct from manifest
       or (select count(*) from memory_tombstone where scope_id=s)<>watermark
       or exists(select from memory_tombstone where scope_id=s and through not between 1 and watermark)
       then return false; end if;
    update memory_scope set recall=true where id=s and valid_until>clock_timestamp();
    return found;
end $$;
revoke all on function memory_restore_digest(uuid),memory_restore_open(uuid,bigint,bigint,text,text) from public;
