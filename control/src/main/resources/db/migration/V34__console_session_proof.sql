create table console_session_proof (
    workspace text not null,
    fingerprint bytea not null,
    key_id varchar(32) not null,
    nonce bytea not null check (octet_length(nonce)=12),
    ciphertext bytea not null check (octet_length(ciphertext) between 17 and 32768),
    primary key (workspace,fingerprint),
    foreign key (workspace,fingerprint) references console_session(workspace,fingerprint) on delete cascade
);
comment on table console_session_proof is '中央身份复核凭据，沿用父会话到期时间，退出、清理和撤销时级联删除';
comment on column console_session_proof.workspace is '会话所属工作区';
comment on column console_session_proof.fingerprint is '绑定标签页及 HttpOnly 凭据的联合摘要';
comment on column console_session_proof.key_id is '外部托管的加密密钥版本';
comment on column console_session_proof.nonce is '本次加密独立生成的 96 位随机数';
comment on column console_session_proof.ciphertext is '访问令牌与中央成员引用的 AES-GCM 密文及认证标签';
