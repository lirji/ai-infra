-- 分页来源显式加入调度。旧来源保持原行为，切换前须先停止旧写者。
alter table task_source_checkpoint add column scheduled boolean not null default false;
comment on column task_source_checkpoint.scheduled is '分页操作是否必须持有该流的有效执行租约';

create table task_work_pool (
    kind text primary key check(kind in ('IMPORT','REPAIR')),
    slots int not null check(slots between 1 and 64),
    tenant_slots int not null check(tenant_slots between 1 and slots),
    backlog int not null check(backlog between 1 and 10000),
    tenant_backlog int not null check(tenant_backlog between 1 and 10000),
    paused boolean not null default false,
    turn bigint not null default 0
);
comment on table task_work_pool is '每池独立的并发预算和轮次，项目在池内最多占一个槽';
comment on column task_work_pool.kind is '导入或维护';
comment on column task_work_pool.slots is '活动作业上限';
comment on column task_work_pool.tenant_slots is '单租户活动上限';
comment on column task_work_pool.backlog is '等待及持租总上限';
comment on column task_work_pool.tenant_backlog is '单租户在本池的在途总上限';
comment on column task_work_pool.paused is '暂停接收及领取并阻断未决提交';
comment on column task_work_pool.turn is '已分派的单调轮次';
insert into task_work_pool(kind,slots,tenant_slots,backlog,tenant_backlog) values('IMPORT',2,1,128,32),('REPAIR',1,1,32,8);

create table task_work (
    job uuid primary key,
    kind text not null references task_work_pool,
    stream uuid not null references task_source_checkpoint,
    tenant_ref text not null,
    project integer not null references project,
    pin text not null check(pin ~ '^[0-9a-f]{64}$'),
    operation text not null check(operation in ('STAGE','APPEND','COMPARE','CHECK','REBUILD')),
    part bigint not null check(case operation when 'STAGE' then part>0 when 'APPEND' then part>=0 else part=0 end),
    queued timestamptz not null default clock_timestamp(),
    deadline timestamptz not null,
    state text not null default 'WAITING' check(state in ('WAITING','RUNNING','DONE','EXPIRED','CANCELED')),
    attempts integer not null default 0 check(attempts between 0 and 3),
    turn bigint not null default 0,
    worker name,
    lease uuid unique,
    expires timestamptz,
    check((state='RUNNING')=(lease is not null)),
    check((operation in ('STAGE','APPEND'))=(kind='IMPORT'))
);
comment on table task_work is '有界分页作业，完成状态与业务变更同事务提交';
comment on column task_work.job is '调度方稳定请求号';
comment on column task_work.kind is '资源池';
comment on column task_work.stream is '登记的来源代际';
comment on column task_work.tenant_ref is '提交时租户';
comment on column task_work.project is '提交时项目';
comment on column task_work.pin is '固定输入摘要';
comment on column task_work.operation is '受限操作';
comment on column task_work.part is '页码或预期窗口修订，维护取零';
comment on column task_work.queued is '首次入队时间';
comment on column task_work.deadline is '绝对截止时间';
comment on column task_work.state is '排队执行或终态';
comment on column task_work.attempts is '累计领取次数';
comment on column task_work.turn is '末次服务轮次';
comment on column task_work.worker is '领取者数据库登录';
comment on column task_work.lease is '每次领取独立的失租隔离凭证';
comment on column task_work.expires is '本次租约截止';
create index task_work_pending on task_work(kind,state,queued) where state in ('WAITING','RUNNING');
create unique index task_work_active on task_work(stream,pin,operation,part) where state in ('WAITING','RUNNING');
create index task_work_tenant on task_work(kind,tenant_ref,turn desc);
create index task_work_project on task_work(kind,project,turn desc);

-- 在池锁下回收失租，队列已满也可以通过领取操作完成清理。
create function sweep_task_work(k text) returns void language sql as $$
    update task_work set lease=null,
        state=case when deadline<=clock_timestamp() or attempts>=3 then 'EXPIRED' else 'WAITING' end
    where kind=k and state in ('WAITING','RUNNING')
        and (deadline<=clock_timestamp() or (state='RUNNING' and expires<=clock_timestamp()))
$$;

create function enqueue_task_work(j uuid,s uuid,h text,op text,n bigint,d timestamptz)
returns text language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare p task_work_pool; old task_work; src task_source_checkpoint;
begin
    select * into strict p from task_work_pool where kind=case when op in ('STAGE','APPEND') then 'IMPORT' else 'REPAIR' end for update;
    perform sweep_task_work(p.kind);
    select * into old from task_work where job=j;
    if found then
        if (old.stream,old.pin,old.operation,old.part,old.deadline) is distinct from (s,h,op,n,d)
            then raise exception 'TASK_WORK_CONFLICT'; end if;
        return old.state;
    end if;
    select c.* into strict src from task_source_checkpoint c join project a on a.id=c.project and a.tenant=c.tenant_ref
        where c.stream_id=s and c.active and c.scheduled and c.page_required;
    if p.paused or d<=clock_timestamp() or d>clock_timestamp()+interval '1 day'
        or (select count(*) from task_work where kind=p.kind and state in ('WAITING','RUNNING'))>=p.backlog
        or (select count(*) from task_work where kind=p.kind and tenant_ref=src.tenant_ref
            and state in ('WAITING','RUNNING'))>=p.tenant_backlog
        then return 'REJECTED'; end if;
    insert into task_work(job,kind,stream,tenant_ref,project,pin,operation,part,deadline)
        values(j,p.kind,s,src.tenant_ref,src.project,h,op,n,d);
    return 'WAITING';
end $$;

-- 仅在分派时串行，先轮租户再轮项目，同项目按排队顺序。派发后立即提交释放池锁。
create function claim_task_work(k text) returns table(job_id uuid,token uuid) language plpgsql
security definer set search_path=pg_catalog,public,pg_temp as $$
declare p task_work_pool; chosen uuid;
begin
    select * into strict p from task_work_pool where kind=k for update;
    perform sweep_task_work(k);
    if p.paused or (select count(*) from task_work where kind=k and state='RUNNING')>=p.slots then return; end if;
    select w.job into chosen from task_work w
      join task_source_checkpoint c on c.stream_id=w.stream and c.active and c.scheduled and c.page_required
        and c.project=w.project and c.tenant_ref=w.tenant_ref
      join project a on a.id=w.project and a.tenant=w.tenant_ref
      where w.kind=k and w.state='WAITING' and w.deadline>clock_timestamp()
        and not exists(select from task_work r where r.kind=k and r.state='RUNNING' and r.project=w.project)
        and (select count(*) from task_work r where r.kind=k and r.state='RUNNING' and r.tenant_ref=w.tenant_ref)<p.tenant_slots
      order by (select max(t.turn) from task_work t where t.kind=k and t.tenant_ref=w.tenant_ref),
               (select max(t.turn) from task_work t where t.kind=k and t.project=w.project),w.queued,w.job limit 1;
    if chosen is null then return; end if;
    update task_work_pool set turn=turn+1 where kind=k;
    return query update task_work set turn=p.turn+1, attempts=attempts+1,state='RUNNING',worker=session_user,
        lease=gen_random_uuid(),expires=least(deadline,clock_timestamp()+interval '120 seconds')
        where job=chosen and state='WAITING' and deadline>clock_timestamp() returning job,lease;
end $$;

-- 开工检查不持池锁。提交前再校验，旧执行者在撤销、重领或失租后只能回滚。
create function check_task_work(s uuid,h text,op text,n bigint,t uuid,finish boolean) returns boolean
language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare src task_source_checkpoint; w task_work;
begin
    if finish then
        select * into strict src from task_source_checkpoint where stream_id=s for share;
    else
        select * into strict src from task_source_checkpoint where stream_id=s;
    end if;
    if not src.scheduled then return t is null; end if;
    if not src.active or not src.page_required or t is null then return false; end if;
    select * into w from task_work where lease=t and stream=s and pin=h and operation=op and part=n
        and worker=session_user and state='RUNNING' and tenant_ref=src.tenant_ref and project=src.project;
    if not found or w.expires<=clock_timestamp() then return false; end if;
    if finish then
        perform 1 from task_work_pool where kind=w.kind and not paused for share;
        if not found then return false; end if;
        update task_work set state='DONE',lease=null where job=w.job and lease=t and expires>clock_timestamp();
        return found;
    end if;
    return exists(select from task_work_pool where kind=w.kind and not paused);
end $$;

-- 取消与提交竞争同一行。终态重查只返回原结果，不能撤消已经发布的业务。
create function cancel_task_work(j uuid) returns text language plpgsql
security definer set search_path=pg_catalog,public,pg_temp as $$
declare result text;
begin
    update task_work set state='CANCELED',lease=null where job=j and state in ('WAITING','RUNNING');
    select state into strict result from task_work where job=j;
    return result;
end $$;
revoke all on function cancel_task_work(uuid),sweep_task_work(text),enqueue_task_work(uuid,uuid,text,text,bigint,timestamptz),
    claim_task_work(text),check_task_work(uuid,text,text,bigint,uuid,boolean) from public;
