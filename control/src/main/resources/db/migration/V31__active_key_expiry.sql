-- 快照只读取未撤销且未过期的凭证。按过期时间定位，避免扫描历史密钥。
create index api_key_active_expiry on api_key(expires desc) where not revoked;
comment on index api_key_active_expiry is '网关授权快照按有效期筛选未撤销密钥';
