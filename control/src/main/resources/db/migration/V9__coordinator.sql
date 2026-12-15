-- 调度锁只覆盖领取与状态提交，绝不在事务中等待模型响应。
create table batch_cursor (
 id smallint primary key check(id=1),
 last_project integer not null default 0
);
comment on table batch_cursor is '共享批次协调器项目轮转位置与短事务互斥行';
comment on column batch_cursor.id is '单调度域固定编号';
comment on column batch_cursor.last_project is '最近一次授予任务的项目编号';
insert into batch_cursor(id) values(1);
create table batch_cipher (
 id char(64) primary key,
 payload bytea not null
);
comment on table batch_cipher is '跨协调器加密批次，最多保留 128 批';
comment on column batch_cipher.id is '密钥标识与幂等键的联合摘要';
comment on column batch_cipher.payload is '绑定批次编号的 AES-GCM 密文，含租约与执行结果';
