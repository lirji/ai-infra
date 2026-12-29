-- 兼容旧网关，历史决策无原始摘要，不将其当作可幂等重放的记录。
alter table decision_log add column receipt_digest text,
                         add column route_revision bigint,
                         add column receipt_version smallint;
comment on column decision_log.receipt_digest is '网关决策回执的规范化内容摘要，同请求异值隔离';
comment on column decision_log.route_revision is '产生决策时读取的项目路由修订';
comment on column decision_log.receipt_version is '持久决策回执契约版本，旧网关为空';
