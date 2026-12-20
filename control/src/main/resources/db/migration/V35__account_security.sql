alter table tenant_role drop constraint tenant_role_actions_check,
 add constraint tenant_role_actions_check check(cardinality(actions)>0 and
 actions <@ array['MONITOR','WORKSPACE','BILLING','KEYS','RELEASE','KEY_ISSUE','KEY_ROTATE','KEY_REVOKE','MODEL_CREATE','MODEL_PUBLISH']);

alter table console_session add column last_seen timestamptz,
 add column client_ip text, add column device text;
comment on column console_session.last_seen is '最近通过会话认证的时间，按分钟合并写入';
comment on column console_session.client_ip is '接入端观察到的对端地址';
comment on column console_session.device is '操作系统类别，不采集原始设备指纹';

create table console_profile(
 workspace text, login text, nickname text not null, avatar text not null,
 primary key(workspace,login)
);
comment on table console_profile is '控制台个人展示偏好，不参与授权';
comment on column console_profile.workspace is '工作区';
comment on column console_profile.login is '已验证的本地账号或独立管理员标识';
comment on column console_profile.nickname is '展示昵称';
comment on column console_profile.avatar is '内置头像代码';

create table console_event(
 id bigint generated always as identity primary key,
 workspace text not null, login text not null, actor text not null,
 event text not null, occurred timestamptz not null default clock_timestamp(),
 client_ip text, device text, browser text, warning boolean not null default false
);
comment on table console_event is '账户活动与安全告警，禁止写入登录凭据';
comment on column console_event.id is '活动流水号';
comment on column console_event.workspace is '工作区';
comment on column console_event.login is '受影响账号，认证前无法识别时为空字符串';
comment on column console_event.actor is '发起操作的账号，未认证时为空字符串';
comment on column console_event.event is '登录、拒绝或会话结束原因代码';
comment on column console_event.occurred is '活动发生时间';
comment on column console_event.client_ip is '登录来源地址';
comment on column console_event.device is '操作系统类别';
comment on column console_event.browser is '浏览器类别';
comment on column console_event.warning is '新环境或连续失败提醒';
create index console_event_user on console_event(workspace,login,id desc);
create index console_event_recent on console_event(workspace,id desc);

create table console_guard(
 workspace text primary key, failures integer not null, until_at timestamptz not null
);
comment on table console_guard is '同工作区多实例共享的应急账号失败计数';
comment on column console_guard.workspace is '应急账号所属工作区';
comment on column console_guard.failures is '当前时段内失败次数';
comment on column console_guard.until_at is '计数或锁定截止时间';
