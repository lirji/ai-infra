-- 只增加兼容列。冲突更新 generation 时保留首次失效时间，连续写入不能掩盖积压。
set local lock_timeout='3s';
alter table usage_dirty add column queued_at timestamptz not null default now();
alter table ledger_dirty add column queued_at timestamptz not null default now();
alter table usage_day_store add column queued_at timestamptz not null default now();
alter table ledger_day add column queued_at timestamptz not null default now();
comment on column usage_dirty.queued_at is '用量桶首次待刷新时间，升级前积压从迁移时算起';
comment on column ledger_dirty.queued_at is '账务桶首次待刷新时间，升级前积压从迁移时算起';
comment on column usage_day_store.queued_at is '用量日初建或全量失效时间，仅未计算时使用';
comment on column ledger_day.queued_at is '账务日初建或全量失效时间，仅未计算时使用';

create or replace function reset_usage_days() returns trigger language plpgsql as $$
begin
    update usage_day_store set queued_at=case when measures is not distinct from null then queued_at else now() end,
        measures=null,generation=gen_random_uuid();
    return null;
end $$;

create or replace function reset_ledger() returns trigger language plpgsql as $$
begin
    update ledger_day set queued_at=case when refreshed is null then queued_at else now() end,refreshed=null;
    return null;
end $$;
