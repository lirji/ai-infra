-- 仅安装在保管侧。运行者不持有封存表查询权，角色目录和题权由保管方同步。
begin;
create schema blind_vault;
revoke all on schema blind_vault from public;
set local search_path=blind_vault,pg_catalog;
create table package(
    run uuid primary key,
    seal text not null check(seal ~ '^[0-9a-f]{64}$'),
    reader name not null,
    custodian name not null default session_user check(custodian<>reader),
    lease uuid not null unique,
    expires timestamptz not null,
    withdrawn boolean not null default false,
    ticket uuid unique,
    questions jsonb not null
);
comment on table package is '每次独立试验仅有一份封存后的无答案运行包';
comment on column package.run is '全局唯一试验编号';
comment on column package.seal is '题族封存摘要';
comment on column package.reader is '独占运行登录';
comment on column package.custodian is '保管侧登记登录';
comment on column package.lease is '绑定当前原始委托和工作代际的租约号';
comment on column package.expires is '题权、委托及租约的最早截止';
comment on column package.withdrawn is '目录变更、权利撤回或版本变更后永久停发';
comment on column package.ticket is '绑定本次运行与租约的唯一领取号';
comment on column package.questions is '保管侧投影，仅读取别名和题面引用';

create function validate_questions() returns trigger language plpgsql as $$
begin
    if jsonb_array_length(new.questions) not between 1 and 10000
       or (select count(distinct q->>'alias') from jsonb_array_elements(new.questions) q)
            <>jsonb_array_length(new.questions)
       or exists(select from jsonb_array_elements(new.questions) q where
            jsonb_typeof(q->'alias') is distinct from 'string' or q->>'alias' !~ '^[0-9a-f]{64}$'
            or jsonb_typeof(q->'questionRef') is distinct from 'string'
            or length(btrim(q->>'questionRef')) not between 1 and 256
            or q-array['alias','questionRef']<>'{}'::jsonb)
       then raise exception 'INVALID_PACKAGE'; end if;
    return new;
end $$;
create trigger validate_questions before insert on package
for each row execute function validate_questions();
create function claim(r uuid,l uuid,pin text) returns uuid language plpgsql security definer
set search_path=pg_catalog,blind_vault,pg_temp as $$
declare a package;
begin
    select * into a from package where run=r and reader=session_user and lease=l and seal=pin for update;
    if not found or a.withdrawn or a.expires<=clock_timestamp() then return null; end if;
    if a.ticket is null then
        update package set ticket=gen_random_uuid() where run=r returning ticket into a.ticket;
    end if;
    return a.ticket;
end $$;
create function read_questions(r uuid,l uuid,t uuid) returns jsonb language plpgsql security definer
set search_path=pg_catalog,blind_vault,pg_temp as $$
declare a package;
begin
    select * into a from package where run=r and reader=session_user and lease=l and ticket=t for share;
    if not found or a.withdrawn or a.expires<=clock_timestamp() then return null; end if;
    return a.questions;
end $$;
create function invalidate(r uuid) returns boolean language plpgsql security definer
set search_path=pg_catalog,blind_vault,pg_temp as $$
begin
    update package set withdrawn=true where run=r and custodian=session_user;
    return found;
end $$;
revoke all on all functions in schema blind_vault from public;
commit;
