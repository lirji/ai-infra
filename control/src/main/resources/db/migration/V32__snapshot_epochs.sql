-- 使用随机版本避免在备份恢复或切换工作区后误复用另一个数据库的配置。
create table snapshot_epoch (
    scope text primary key check(scope in ('AUTH','ROUTE')),
    token uuid not null default gen_random_uuid()
);
comment on table snapshot_epoch is '网关增量快照版本，随源表变更原子提交';
comment on column snapshot_epoch.scope is '授权或路由及配额';
comment on column snapshot_epoch.token is '不可跨版本复用的随机标识';
insert into snapshot_epoch(scope) values ('AUTH'),('ROUTE');

-- 每条写语句只更新一次。含直接运维 SQL、批量变更与清表，事务回滚时版本一起回滚。
create function invalidate_snapshot() returns trigger language plpgsql as $$
begin
    update snapshot_epoch set token=gen_random_uuid() where scope=tg_argv[0];
    return null;
end $$;
create trigger refresh_auth after insert or update or delete or truncate on api_key
for each statement execute function invalidate_snapshot('AUTH');
do $$
declare source text;
begin
    foreach source in array array['project','fleet','route_revision','deployment','gateway_guard','model_profile','openai_text_rate']
    loop
        execute format('create trigger refresh_routes after insert or update or delete or truncate on %I
            for each statement execute function invalidate_snapshot(''ROUTE'')',source);
    end loop;
end $$;
