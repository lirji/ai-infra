create table fleet (
 project int primary key references project,
 strategy text not null check(strategy in ('round','least','prefix')),
 weights int[] not null check(array_length(weights,1)=3 and 0<=all(weights) and 100>=all(weights) and 0<any(weights)),
 rpm int not null check(rpm between 1 and 100000),
 tpm int not null check(tpm between 1 and 100000000),
 parallel int not null check(parallel between 1 and 16),
 strict boolean not null,
 generation bigint not null default 1
);
comment on table fleet is '项目路由与准入规则';
comment on column fleet.project is '项目编号';
comment on column fleet.strategy is '路由策略编码';
comment on column fleet.weights is '三个本地副本的权重，零为排空';
comment on column fleet.rpm is '每分钟请求限额';
comment on column fleet.tpm is '每分钟预留及实际令牌上限';
comment on column fleet.parallel is '项目全局并发上限';
comment on column fleet.strict is '启用共享强制配额';
comment on column fleet.generation is '规则乐观锁版本';
insert into fleet(project,strategy,weights,rpm,tpm,parallel,strict)
select id,'round',array[1,1,1],600,200000,8,false from project;

create table reservation (
 id uuid primary key,project int not null references fleet,
 started timestamptz not null default clock_timestamp(),
 budget int not null check(budget>0), used int check(used>=0), closed boolean not null default false
);
comment on table reservation is '分钟配额预留，未知消耗保留原预算';
comment on column reservation.id is '网关请求标识';
comment on column reservation.project is '项目范围';
comment on column reservation.started is '数据库授予时间';
comment on column reservation.budget is '初始预留令牌';
comment on column reservation.used is '实际消耗，空表示未知';
comment on column reservation.closed is '请求已结束';
create index reservation_range on reservation(project,started);

create table lab_run (
 id uuid primary key,project int not null references project,created timestamptz default now(),
 actor text not null,result jsonb not null
);
comment on table lab_run is '隔离的模拟流量实验，含原始测量样本';
comment on column lab_run.id is '任务编号';
comment on column lab_run.project is '所属项目';
comment on column lab_run.created is '入库时间';
comment on column lab_run.actor is '发起人';
comment on column lab_run.result is '数据版本、参数、指标和原始样本';
create index lab_project on lab_run(project,created desc);
