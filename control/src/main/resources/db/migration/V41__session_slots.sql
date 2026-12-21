-- 旧签发入口没有 slot 列，迁移与触发器同时生效。保留所有仍存在的会话及其关联凭据。
alter table console_session add column slot smallint;
comment on column console_session.slot is '工作区会话容量槽，0 至 1023，随撤销或过期删除释放';
with ranked as (
    select workspace,fingerprint,row_number() over(partition by workspace order by fingerprint)-1 n
    from console_session
)
update console_session s set slot=r.n from ranked r
where (s.workspace,s.fingerprint)=(r.workspace,r.fingerprint);
alter table console_session alter column slot set not null,
    add constraint console_session_slot_bounds check(slot between 0 and 1023),
    add constraint console_session_unique_slot unique(workspace,slot);

-- 先从随机分布的摘要选起点。只有空槽才尝试事务锁，锁内再次读取，防止另一签发事务恰好已提交。
-- 并发占用时跳过该槽，事务回滚自动释放。唯一约束是新旧客户端共同的容量上限。
create function assign_session_slot() returns trigger language plpgsql as $$
declare
    first_slot int := get_byte(new.fingerprint,0)*4 + get_byte(new.fingerprint,1)%4;
    candidate int;
begin
    for candidate in
        select (first_slot+i)%1024 from generate_series(0,1023) i
        where not exists(select from console_session s
                         where s.workspace=new.workspace and s.slot=(first_slot+i)%1024)
    loop
        if pg_try_advisory_xact_lock(hashtextextended(new.workspace,41000+candidate)) then
            if not exists(select from console_session s where s.workspace=new.workspace and s.slot=candidate) then
                new.slot:=candidate;
                return new;
            end if;
        end if;
    end loop;
    -- 容量用尽，旧、新入口都按插入零行返回 429。
    return null;
end $$;
create trigger console_session_assign before insert on console_session
    for each row when (new.slot is null) execute function assign_session_slot();
