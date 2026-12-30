-- 仅新来源允许脱离归档封口，旧代仍按原件复算。
alter table task_source_checkpoint add column delta_required boolean not null default false
    check(not delta_required or pack_required);
comment on column task_source_checkpoint.delta_required is '只接受第四版清单，逐页提交独立固定的步骤变更';

create table task_projection_delta (
    stream_id uuid not null,
    sequence_no bigint not null,
    page_no integer not null,
    payload text not null check(octet_length(payload) between 1 and 8388608),
    digest text not null check(digest=encode(sha256(convert_to(payload,'UTF8')),'hex')),
    primary key(stream_id,sequence_no,page_no),
    foreign key(stream_id,sequence_no,page_no) references task_ingest_page(stream_id,sequence_no,page_no)
);
comment on table task_projection_delta is '仅供受限作业恢复的逐页步骤变更，封口前无业务可见性';
comment on column task_projection_delta.stream_id is '来源代际';
comment on column task_projection_delta.sequence_no is '来源批次序号';
comment on column task_projection_delta.page_no is '跨包连续页号';
comment on column task_projection_delta.payload is '规范化的本页变更、事件指纹及已用查单引用，不含原文';
comment on column task_projection_delta.digest is '独立清单固定的变更摘要';
