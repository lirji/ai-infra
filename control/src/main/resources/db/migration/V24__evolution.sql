alter table gateway_ticket add column fingerprint text;
comment on column gateway_ticket.fingerprint is '请求内容摘要，旧版请求可空，原文不落库';
create index ticket_owner_minute on gateway_ticket(project,owner_key,created);
create index ticket_model_minute on gateway_ticket(project,model,created);
create index ticket_expiry on gateway_ticket(created);
create index ticket_request on gateway_ticket(project,owner_key,request_id);
create index audit_recent on audit(project,created desc);

create table model_profile(
 project int not null, deployment uuid not null, version int not null check(version>0),
 context_limit int not null check(context_limit between 1 and 10000000),
 streaming boolean not null, enabled boolean not null, changed timestamptz not null default now(),
 primary key(project,deployment),foreign key(project,deployment) references deployment(project,id));
comment on table model_profile is '部署能力声明及项目停用开关，不扩大渠道许可';
comment on column model_profile.project is '项目边界';
comment on column model_profile.deployment is '不可变的渠道模型绑定';
comment on column model_profile.version is '编辑冲突版本';
comment on column model_profile.context_limit is '平台允许的输入和预留输出合计上限，按平台分词器估算';
comment on column model_profile.streaming is '是否允许流式请求';
comment on column model_profile.enabled is '快照生效后是否允许使用该部署';
comment on column model_profile.changed is '上次修改时间';

create table event_outbox(
 seq bigint generated always as identity primary key, project int not null,
 topic text not null, reference text not null, created timestamptz not null default clock_timestamp());
comment on table event_outbox is '与用量、审核或变更同事务提交的待投递事件';
comment on column event_outbox.seq is '投递去重编号';
comment on column event_outbox.project is '事件所属项目';
comment on column event_outbox.topic is '稳定事件类型';
comment on column event_outbox.reference is '用量请求号或配置版本';
comment on column event_outbox.created is '产生时间';
create index event_age on event_outbox(created);
create index event_pending on event_outbox(project,seq);
create table event_history(
 project int not null,seq bigint not null,topic text not null,reference text not null,
 created timestamptz not null,delivered timestamptz not null default clock_timestamp(),
 primary key(project,seq)) partition by hash(project);
comment on table event_history is '按项目分区的运营事件收件箱，不作为计费依据';
comment on column event_history.project is '项目边界';
comment on column event_history.seq is '来源事件序号';
comment on column event_history.topic is '事件类型';
comment on column event_history.reference is '事件对应的原始记录编号';
comment on column event_history.created is '产生时间';
comment on column event_history.delivered is '本地投递时间';
do $$
declare i int; field text;
begin
 for i in 0..3 loop
  execute format('create table event_history_%s partition of event_history for values with (modulus 4,remainder %s)',i,i);
  execute format('comment on table event_history_%s is %L',i,'运营事件分区 '||i);
  for field in select attname from pg_attribute where attrelid='event_history'::regclass and attnum>0 loop
   execute format('comment on column event_history_%s.%I is %L',i,field,
    (select col_description(attrelid,attnum) from pg_attribute where attrelid='event_history'::regclass and attname=field));
  end loop;
 end loop;
end $$;
create function enqueue_platform_event() returns trigger language plpgsql as $$
begin
 if new.project is not null then
  insert into event_outbox(project,topic,reference)
   values(new.project,tg_argv[0],to_jsonb(new)->>tg_argv[1]);
 end if;
 return new;
end $$;
create trigger usage_created after insert on usage_record for each row execute function enqueue_platform_event('USAGE','id');
create trigger charge_confirmed after insert on charge_review for each row execute function enqueue_platform_event('CHARGE','id');
create trigger policy_changed after insert on audit for each row execute function enqueue_platform_event('CHANGE','version');
