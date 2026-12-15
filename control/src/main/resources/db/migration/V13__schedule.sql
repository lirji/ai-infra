-- 调度索引不保存提示词、回答或原始密钥，历史密文由网关首次启动时补齐索引。
create table batch_lane(project integer primary key,served bigint not null default 0);
comment on table batch_lane is '按项目分区的调度轮转队列';
comment on column batch_lane.project is '项目编号';
comment on column batch_lane.served is '上次授予任务的全局顺序号';
create sequence batch_turn;
alter table batch_cipher
 add column project integer,
 add column owner_hash text,
 add column birth bigint,
 add column expires bigint,
 add column priority smallint,
 add column eligible bigint,
 add column worker text,
 add column lease_end bigint,
 add column waiting integer,
 add column failed integer,
 add column uncertain integer;
comment on table batch_cipher is '加密批次与可检索状态，每个项目独立背压';
comment on column batch_cipher.project is '所属调度项目';
comment on column batch_cipher.owner_hash is '凭证编号摘要';
comment on column batch_cipher.birth is '提交秒时间戳';
comment on column batch_cipher.expires is '保留到期秒时间戳';
comment on column batch_cipher.priority is '优先级 0 普通 1 加急，普通任务等待三十秒后提升';
comment on column batch_cipher.eligible is '最早可领取秒时间戳，无可领取项为空';
comment on column batch_cipher.worker is '当前持有租约的工作进程';
comment on column batch_cipher.lease_end is '租约到期秒时间戳';
comment on column batch_cipher.waiting is '待执行条目数';
comment on column batch_cipher.failed is '确定失败的终态条目数';
comment on column batch_cipher.uncertain is '结果未知的隔离条目数';
create unique index batch_worker on batch_cipher(worker) where worker is not null;
create index batch_claim on batch_cipher(project,eligible,birth) where eligible is not null;
create index batch_expiry on batch_cipher(expires);
create index batch_lease on batch_cipher(lease_end) where lease_end is not null;
create index batch_owner on batch_cipher(project,owner_hash);
