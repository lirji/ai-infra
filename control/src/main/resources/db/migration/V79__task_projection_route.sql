-- 只切换第四版发布时使用的计算输入。读取仍走同一已封口版本，回退不复制或重放业务事件。
alter table task_source_checkpoint add column projection_generation bigint not null default 1 check(projection_generation>0),
    add column projection_mode text not null default 'ARCHIVE'
        check(projection_mode='ARCHIVE' or (projection_mode='DELTA' and delta_required));
comment on column task_source_checkpoint.projection_generation is '计算路径切换代际，阻止在途旧代发布';
comment on column task_source_checkpoint.projection_mode is '归档重算或增量封口，默认归档';

create table task_projection_comparison (
    stream_id uuid not null,
    generation bigint not null,
    sequence_no bigint not null,
    archive_digest text not null check(archive_digest ~ '^[a-f0-9]{64}$'),
    delta_digest text not null check(delta_digest ~ '^[a-f0-9]{64}$'),
    differences integer not null check(differences>=0),
    checked_by text not null default session_user,
    checked_at timestamptz not null default clock_timestamp(),
    primary key(stream_id,generation,sequence_no),
    foreign key(stream_id,sequence_no) references task_source_batch(stream_id,sequence_no)
);
comment on table task_projection_comparison is '同一批次原件、增量及已发布数据的对照记录';
comment on column task_projection_comparison.stream_id is '来源代际';
comment on column task_projection_comparison.generation is '比对时计算路径代际';
comment on column task_projection_comparison.sequence_no is '已发布来源批次序号';
comment on column task_projection_comparison.archive_digest is '独立原件复算报告和完整投影摘要';
comment on column task_projection_comparison.delta_digest is '逐页恢复报告和完整投影摘要';
comment on column task_projection_comparison.differences is '与已发布投影有差异的工单数';
comment on column task_projection_comparison.checked_by is '受限核对身份';
comment on column task_projection_comparison.checked_at is '数据库核对时间';

create table task_projection_switch (
    ticket uuid primary key,
    stream_id uuid not null references task_source_checkpoint(stream_id),
    generation bigint not null,
    mode text not null check(mode in ('ARCHIVE','DELTA')),
    through_sequence bigint not null,
    actor text not null default session_user,
    switched_at timestamptz not null default clock_timestamp(),
    unique(stream_id,generation)
);
comment on table task_projection_switch is '发布计算路径切换及回退历史';
comment on column task_projection_switch.ticket is '独立切换审批号';
comment on column task_projection_switch.stream_id is '来源代际';
comment on column task_projection_switch.generation is '生效后的计算路径代际';
comment on column task_projection_switch.mode is '生效模式';
comment on column task_projection_switch.through_sequence is '切换时已提交的最后来源批次';
comment on column task_projection_switch.actor is '切换登录身份';
comment on column task_projection_switch.switched_at is '实际切换时间';

create function switch_task_projection(source_id uuid, expected_generation bigint, desired text,
    expected_sequence bigint, approval uuid) returns bigint language plpgsql security definer
set search_path=pg_catalog,public,pg_temp as $$
declare current_source task_source_checkpoint%rowtype; prior task_projection_switch%rowtype;
begin
    perform 1 from project p join task_source_checkpoint c on c.project=p.id and c.tenant_ref=p.tenant
        where c.stream_id=source_id for no key update of p;
    if not found then raise exception 'PROJECTION_SCOPE'; end if;
    select * into strict current_source from task_source_checkpoint where stream_id=source_id for update;
    select * into prior from task_projection_switch where ticket=approval;
    if found then
        if (prior.stream_id,prior.generation,prior.mode,prior.through_sequence,prior.actor)
            is distinct from (source_id,expected_generation+1,desired,expected_sequence,session_user::text)
            then raise exception 'PROJECTION_CONFLICT'; end if;
        return prior.generation;
    end if;
    if not current_source.active or not current_source.delta_required
        or current_source.projection_generation is distinct from expected_generation
        or current_source.next_sequence-1 is distinct from expected_sequence
        or current_source.projection_mode=desired then raise exception 'PROJECTION_CONFLICT'; end if;
    -- 只承认当前代最后两个不同批次。比对后修复过任一投影则必须重新核查。
    if desired='DELTA' and (
        exists(select 1 from task_isolation r where (r.project,r.tenant_ref,r.app)=
            (current_source.project,current_source.tenant_ref,current_source.app))
        or (select count(*) from task_projection_comparison x
            join task_source_batch b using(stream_id,sequence_no)
            where x.stream_id=source_id and x.generation=expected_generation
              and x.sequence_no in (expected_sequence-1,expected_sequence)
              and x.archive_digest=x.delta_digest and x.differences=0
              and (x.sequence_no<>expected_sequence or b.input_digest=current_source.last_digest)
              and not exists(select 1 from task_projection_repair r where r.project=b.project
                and r.version=b.version and r.repaired_at>=x.checked_at))<>2
        ) then raise exception 'PROJECTION_NOT_READY'; end if;
    update task_source_checkpoint set projection_generation=expected_generation+1,projection_mode=desired
        where stream_id=source_id;
    insert into task_projection_switch(ticket,stream_id,generation,mode,through_sequence)
        values(approval,source_id,expected_generation+1,desired,expected_sequence);
    return expected_generation+1;
end;
$$;
revoke execute on function switch_task_projection(uuid,bigint,text,bigint,uuid) from public;
comment on function switch_task_projection(uuid,bigint,text,bigint,uuid) is '按审批号及期望位点切换计算路径，回退保留已发布事实';

-- 已记录的双读差异立即终止增量写入资格，保留原始差异证据。
create function demote_task_projection() returns trigger language plpgsql security definer
set search_path=pg_catalog,public,pg_temp as $$
declare moved task_source_checkpoint%rowtype;
begin
    if new.archive_digest<>new.delta_digest or new.differences>0 then
        update task_source_checkpoint set projection_mode='ARCHIVE',projection_generation=projection_generation+1
            where stream_id=new.stream_id and projection_generation=new.generation and projection_mode='DELTA'
            returning * into moved;
        if found then
            insert into task_projection_switch(ticket,stream_id,generation,mode,through_sequence)
                values(gen_random_uuid(),new.stream_id,moved.projection_generation,'ARCHIVE',moved.next_sequence-1);
        end if;
    end if;
    return new;
end;
$$;
create trigger projection_difference after insert or update on task_projection_comparison
    for each row execute function demote_task_projection();
