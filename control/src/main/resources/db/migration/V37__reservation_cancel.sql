create table reservation_cancel(
 id uuid primary key,
 project int not null references project(id)
);
comment on table reservation_cancel is '确认未发出生成请求的取消凭据，阻止迟到预留';
comment on column reservation_cancel.id is '原始请求编号';
comment on column reservation_cancel.project is '与预算锁一致的项目编号';
