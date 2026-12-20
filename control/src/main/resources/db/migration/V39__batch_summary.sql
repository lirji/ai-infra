alter table batch_cipher add column item_count integer, add column succeeded_count integer,
 add column finished_count integer, add column summary_token uuid;
comment on column batch_cipher.item_count is '批次条目数，旧密文为空';
comment on column batch_cipher.succeeded_count is '明确成功数';
comment on column batch_cipher.finished_count is '含取消和未知结果的终态数';
comment on column batch_cipher.summary_token is '进度与密文同时写入的版本标记';

-- 滚动升级内旧版仍可写密文，作废旧进度后列表才会按需解密。
create function invalidate_batch_summary() returns trigger language plpgsql as $$
begin
 if new.summary_token is not distinct from old.summary_token then
  new.item_count:=null;
  new.summary_token:=null;
 end if;
 return new;
end $$;
create trigger invalidate_batch_summary before update of payload on batch_cipher
 for each row execute function invalidate_batch_summary();
