-- 停旧写者后由独立作业选择新流。分页收据不代表已发布。
alter table task_source_checkpoint add column page_required boolean not null default false;
comment on column task_source_checkpoint.page_required is '仅允许按页验收后封口的新代来源';

create table task_ingest_page (
    stream_id uuid not null references task_source_checkpoint(stream_id),
    sequence_no bigint not null check(sequence_no>0),
    input_digest text not null check(input_digest ~ '^[a-f0-9]{64}$'),
    page_no int not null check(page_no between 1 and 1000),
    page_ref varchar(128) not null,
    page_digest text not null check(page_digest ~ '^[a-f0-9]{64}$'),
    through_offset bigint not null check(through_offset>=0),
    row_count int not null check(row_count between 0 and 500),
    byte_count int not null check(byte_count between 1 and 8388608),
    accepted_at timestamptz not null default clock_timestamp(),
    primary key(stream_id,sequence_no,page_no),
    unique(stream_id,sequence_no,page_ref)
);
comment on table task_ingest_page is '来源封包的逐页收据，原件在获准归档保管';
comment on column task_ingest_page.stream_id is '来源代际';
comment on column task_ingest_page.sequence_no is '封包序号';
comment on column task_ingest_page.input_digest is '独立登记的封包原始摘要';
comment on column task_ingest_page.page_no is '封包内页序号';
comment on column task_ingest_page.page_ref is '来源页批号';
comment on column task_ingest_page.page_digest is '页头原始摘要，含事件文件摘要';
comment on column task_ingest_page.through_offset is '本页结束位点';
comment on column task_ingest_page.row_count is '已核事件数';
comment on column task_ingest_page.byte_count is '页头和事件原始总字节数';
comment on column task_ingest_page.accepted_at is '服务端验收时间';

create table task_projection_seal (
    project integer not null,
    version text not null,
    task_id uuid not null,
    revision bigint not null,
    item_digest text not null check(item_digest ~ '^[a-f0-9]{64}$'),
    primary key(project,version,task_id),
    unique(revision),
    foreign key(project,version) references task_value_snapshot(project,version),
    foreign key(project,task_id) references task_identity(project,id)
);
comment on table task_projection_seal is '独立于时间线保留的版本、原修订和重建校验摘要';
comment on column task_projection_seal.project is '项目';
comment on column task_projection_seal.version is '原核算版本';
comment on column task_projection_seal.task_id is '不可变工单号';
comment on column task_projection_seal.revision is '时间线原始修订号';
comment on column task_projection_seal.item_digest is '投影和全部事件指纹、请求归属的规范化摘要';

-- 只记本地恢复记录，明确与正常发布的待发通知隔离。
create table task_projection_repair (
    repair_id bigint generated always as identity primary key,
    project integer not null,
    version text not null,
    input_digest text not null,
    affected int not null check(affected>0),
    db_actor text not null default current_user,
    repaired_at timestamptz not null default clock_timestamp(),
    foreign key(project,version) references task_value_snapshot(project,version)
);
comment on table task_projection_repair is '离线投影恢复审计，不接入待发队列';
comment on column task_projection_repair.repair_id is '本地恢复序号';
comment on column task_projection_repair.project is '受影响项目';
comment on column task_projection_repair.version is '原始核算版本';
comment on column task_projection_repair.input_digest is '本次复核原件摘要';
comment on column task_projection_repair.affected is '实际修复行数';
comment on column task_projection_repair.db_actor is '受限数据库作业身份';
comment on column task_projection_repair.repaired_at is '恢复写入时刻';
