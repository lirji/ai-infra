-- 仅全新来源启用，不推断历史页原文。暂存区与可见时间线隔离。
alter table task_source_checkpoint add column stage_events boolean not null default false
    check(not stage_events or page_required);
comment on column task_source_checkpoint.stage_events is '按页登记事件指纹并要求与最终投影逐条一致';

create table task_staged_event (
    stream_id uuid not null,
    sequence_no bigint not null,
    page_no integer not null,
    row_no integer not null check(row_no between 1 and 500),
    task_ref varchar(128) not null,
    run_ref varchar(128) not null,
    event_id varchar(128) not null,
    stream_ref varchar(128) not null,
    event_sequence bigint not null check(event_sequence>0),
    fingerprint text not null check(fingerprint ~ '^[0-9a-f]{64}$'),
    primary key(stream_id,sequence_no,page_no,row_no),
    unique(stream_id,sequence_no,event_id),
    unique(stream_id,sequence_no,stream_ref,event_sequence),
    foreign key(stream_id,sequence_no,page_no) references task_ingest_page(stream_id,sequence_no,page_no)
);
comment on table task_staged_event is '封口前的受限事件定位和指纹，禁止用于业务读取';
comment on column task_staged_event.stream_id is '来源代际';
comment on column task_staged_event.sequence_no is '封包顺序';
comment on column task_staged_event.page_no is '原件页号';
comment on column task_staged_event.row_no is '原件页内行号';
comment on column task_staged_event.task_ref is '来源工单';
comment on column task_staged_event.run_ref is '工单内运行引用';
comment on column task_staged_event.event_id is '来源事件唯一标识';
comment on column task_staged_event.stream_ref is '事件顺序所属流';
comment on column task_staged_event.event_sequence is '事件在所属流内的序号';
comment on column task_staged_event.fingerprint is '规范事件内容摘要';
