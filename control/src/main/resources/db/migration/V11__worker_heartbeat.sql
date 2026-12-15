create table worker_heartbeat (
 node text primary key,
 seen timestamptz not null
);
comment on table worker_heartbeat is '跨网关汇总的批处理工作节点心跳';
comment on column worker_heartbeat.node is '已验证工作节点标识';
comment on column worker_heartbeat.seen is '最近一次领取或续租时间';
