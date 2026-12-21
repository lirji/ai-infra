-- 同一数据库时钟覆盖版本写入、事务提交、节点拉取发布及回执到达。旧版本没有起点，不能回填零。
alter table policy add column version_at timestamptz;
comment on column policy.version_at is '最近一次实际版本变更的数据库时刻，包含提交前的等待';
create function stamp_policy_version() returns trigger language plpgsql as $$
begin
    new.version_at:=clock_timestamp();
    return new;
end $$;
create trigger stamp_policy_version before update of version on policy for each row
    when(old.version is distinct from new.version) execute function stamp_policy_version();

alter table policy_receipt add column apply_us bigint check(apply_us>=0);
comment on column policy_receipt.apply_us is '本次回执若为当前版本首次确认则输出传播微秒，重复心跳或过时版本为空';
