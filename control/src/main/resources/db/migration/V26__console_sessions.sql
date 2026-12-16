create table console_session (
    workspace text not null,
    fingerprint bytea not null check(octet_length(fingerprint)=32),
    login text not null,
    subject text,
    binding bytea not null check(octet_length(binding)=32),
    expires_at timestamptz not null,
    primary key (workspace,fingerprint)
);
comment on table console_session is '共享控制台会话，撤销时立即删除，过期后拒绝读取';
comment on column console_session.workspace is '工作区隔离标识';
comment on column console_session.fingerprint is '标签页标识和随机 Cookie 的联合摘要';
comment on column console_session.login is '签发时的本地账号，权限按请求重新解析';
comment on column console_session.subject is '企业主体标识，本地账号为空';
comment on column console_session.binding is '由随机 Cookie 绑定账号、身份配置和到期时间的校验值';
comment on column console_session.expires_at is '绝对过期时间，不随访问延长';
create index console_session_expiry on console_session(workspace,expires_at);
