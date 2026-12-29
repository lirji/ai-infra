-- 同一应用先停旧写者再登记独立流。每次提交一个完整且已固定的窗口修订。
create table task_source_checkpoint (
    stream_id uuid primary key,
    project integer not null references project(id),
    tenant_ref varchar(128) not null,
    app varchar(128) not null,
    source_ref varchar(128) not null,
    mapping_revision varchar(128) not null,
    active boolean not null default false,
    next_sequence bigint not null default 1 check(next_sequence>0),
    through_offset bigint not null default 0 check(through_offset>=0),
    coverage_until bigint not null default 0 check(coverage_until>=0),
    last_digest text not null default repeat('0',64) check(last_digest ~ '^[a-f0-9]{64}$')
);
create unique index task_active_stream on task_source_checkpoint(project,tenant_ref,app) where active;
create index task_stream_scope on task_source_checkpoint(project,tenant_ref,app);
comment on table task_source_checkpoint is '独立来源登记及完整窗口序列提交水位';
comment on column task_source_checkpoint.stream_id is '固定范围和流代际的登记编号';
comment on column task_source_checkpoint.project is '平台项目';
comment on column task_source_checkpoint.tenant_ref is '业务租户';
comment on column task_source_checkpoint.app is '独占写入的应用';
comment on column task_source_checkpoint.source_ref is '步骤生产者';
comment on column task_source_checkpoint.mapping_revision is '来源映射版本';
comment on column task_source_checkpoint.active is '是否可接收新批次';
comment on column task_source_checkpoint.next_sequence is '下一独立封包序号';
comment on column task_source_checkpoint.through_offset is '已确认来源位点';
comment on column task_source_checkpoint.coverage_until is '来源覆盖截止 UTC 秒';
comment on column task_source_checkpoint.last_digest is '前一完整受限输入原始字节摘要';

create table task_source_batch (
    stream_id uuid not null references task_source_checkpoint(stream_id),
    batch_ref varchar(128) not null,
    sequence_no bigint not null,
    from_offset bigint not null,
    through_offset bigint not null,
    previous_digest text not null,
    input_digest text not null check(input_digest ~ '^[a-f0-9]{64}$'),
    archive_ref varchar(128) not null,
    project integer not null,
    version text not null,
    primary key(stream_id,batch_ref),
    unique(stream_id,sequence_no),
    unique(project,version),
    foreign key(project,version) references task_value_snapshot(project,version)
);
comment on table task_source_batch is '完整封包提交回执和受控原件定位';
comment on column task_source_batch.stream_id is '来源流代际';
comment on column task_source_batch.batch_ref is '批次号';
comment on column task_source_batch.sequence_no is '流内提交序号';
comment on column task_source_batch.from_offset is '起点，不含';
comment on column task_source_batch.through_offset is '终点，含';
comment on column task_source_batch.previous_digest is '上批输入摘要';
comment on column task_source_batch.input_digest is '本批输入摘要';
comment on column task_source_batch.archive_ref is '受控归档引用';
comment on column task_source_batch.project is '项目';
comment on column task_source_batch.version is '同事务内创建的核算版本';
