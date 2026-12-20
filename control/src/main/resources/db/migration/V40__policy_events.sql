-- 只发送失效信号，不发送租约、策略或身份。PostgreSQL 在事务提交后广播。
create function signal_policy_change() returns trigger language plpgsql as $$
begin
 perform pg_notify('nexus_snapshot','refresh');
 return null;
end $$;
create trigger notify_version after update of version on policy for each row
 when(old.version is distinct from new.version) execute function signal_policy_change();
create trigger notify_epoch after update of token on snapshot_epoch for each statement
 execute function signal_policy_change();

create table policy_receipt(
 node text primary key check(node in ('A','B')),
 version bigint not null check(version>0),
 seen timestamptz not null
);
comment on table policy_receipt is '仅记录正式网关最近一次已发布的策略版本';
comment on column policy_receipt.node is '正式网关 A 或 B';
comment on column policy_receipt.version is '本节点已应用的策略版本';
comment on column policy_receipt.seen is '控制面收到有效确认的时间';

-- 首次滚动前使用两个旧节点自身的版本初始化，旧网关持续通过心跳刷新。
-- 一旦节点使用独立回执，就不再接受共享值替代它。
create view cluster_policy_state as
 select p.version,case when n.online=2 then least(p.version,n.applied) else 0 end ack,
 case when n.online=2 then n.oldest end seen
 from policy p cross join lateral (
   select count(*) online,min(least(g.version,coalesce(r.version,p.ack))) applied,
     min(least(g.seen,coalesce(r.seen,p.seen))) oldest
   from gateway_node g left join policy_receipt r using(node)
   where g.node in ('A','B') and g.seen>now()-interval '7 seconds'
     and coalesce(r.seen,p.seen)>now()-interval '7 seconds'
 ) n;
comment on view cluster_policy_state is '按在线心跳与各节点确认的最小版本判定收敛';
