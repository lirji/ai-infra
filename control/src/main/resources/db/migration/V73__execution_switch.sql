-- 既有只读统计保持开放。付费作业必须显式开通，停用再开放不恢复旧代授权。
create table execution_switch (
    channel text primary key check(channel in ('ANALYSIS','PAID')),
    enabled boolean not null,
    generation bigint not null check(generation>0)
);
comment on table execution_switch is '执行通道总开关，切换时严格推进代际';
comment on column execution_switch.channel is '只读核查或付费执行';
comment on column execution_switch.enabled is '是否允许新工作和执行提交';
comment on column execution_switch.generation is '当前授权代际';
insert into execution_switch values('ANALYSIS',true,1),('PAID',false,1);

create table execution_switch_log (
    channel text not null references execution_switch(channel),
    generation bigint not null,
    enabled boolean not null,
    ticket uuid unique not null,
    actor text not null default session_user,
    changed_at timestamptz not null default clock_timestamp(),
    primary key(channel,generation)
);
comment on table execution_switch_log is '执行开关切换历史，指令精确重投不再次切换';
comment on column execution_switch_log.channel is '受控执行通道';
comment on column execution_switch_log.generation is '切换后的代际';
comment on column execution_switch_log.enabled is '切换后的状态';
comment on column execution_switch_log.ticket is '独立审批指令编号';
comment on column execution_switch_log.actor is '执行切换的数据库登录身份';
comment on column execution_switch_log.changed_at is '实际切换时间';

create function change_execution_switch(kind text, expected bigint, desired boolean, command_id uuid)
returns bigint language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
declare gate execution_switch%rowtype; prior execution_switch_log%rowtype;
begin
    select * into strict gate from execution_switch where channel=kind for update;
    select * into prior from execution_switch_log where ticket=command_id;
    if found then
        if (prior.channel,prior.generation,prior.enabled,prior.actor)
            is distinct from (kind,expected+1,desired,session_user::text) then raise exception 'SWITCH_CONFLICT'; end if;
        return prior.generation;
    end if;
    if gate.generation is distinct from expected or gate.enabled=desired then raise exception 'SWITCH_CONFLICT'; end if;
    update execution_switch set enabled=desired,generation=generation+1 where channel=kind;
    insert into execution_switch_log(channel,generation,enabled,ticket) values(kind,expected+1,desired,command_id);
    return expected+1;
end;
$$;
revoke execute on function change_execution_switch(text,bigint,boolean,uuid) from public;
comment on function change_execution_switch(text,bigint,boolean,uuid) is '独立运维按预期代际切换通道，保留审批记录';

alter table analysis_job add column switch_generation bigint not null default 1;
comment on column analysis_job.switch_generation is '受理时只读通道代际，停用后只允许查询和取消旧作业';
