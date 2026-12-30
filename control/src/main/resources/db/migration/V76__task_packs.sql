-- 旧流不自动切换新归档格式，跨包读取必须启用逐页指纹。
alter table task_source_checkpoint add column pack_required boolean not null default false
    check(not pack_required or stage_events);
comment on column task_source_checkpoint.pack_required is '只接受带连续分包清单的第三版来源';
