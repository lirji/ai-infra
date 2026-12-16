create table incident_note (
 id uuid primary key default gen_random_uuid(),
 project int not null references project,
 request_id uuid not null,
 workspace text not null,
 status int not null,
 signal text not null,
 remedy text not null check(remedy in ('ROLLBACK','CAPACITY','ACCESS','QUOTA','PROVIDER','POOL','RETRY_LATER')),
 outcome text not null check(outcome in ('RESOLVED','PERSISTING')),
 actor text not null,
 created timestamptz not null default now(),
 unique(project,workspace,request_id,remedy,outcome)
);
comment on table incident_note is '项目故障处置经验，只记录已发生的异常和人工复核结论';
comment on column incident_note.id is '经验记录编号';
comment on column incident_note.project is '项目边界';
comment on column incident_note.request_id is '故障请求编号';
comment on column incident_note.workspace is '服务端工作区';
comment on column incident_note.status is '网关或上游状态，缺失时为零';
comment on column incident_note.signal is '异常阶段';
comment on column incident_note.remedy is '人工报告的处置方法';
comment on column incident_note.outcome is '人工核实的处置结果';
comment on column incident_note.actor is '记录人';
comment on column incident_note.created is '入库时间';
create index incident_note_recent on incident_note(project,workspace,created desc);
