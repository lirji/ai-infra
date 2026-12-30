-- 将日分区及原位存储的增量纳入同一次隔离恢复。由备份外的可信登记方固定。
alter table task_recovery add column delta_digest text check(delta_digest ~ '^[0-9a-f]{64}$');
comment on column task_recovery.delta_digest is '应用内全部逐页增量的独立摘要，旧无增量镜像可空';

create function recovery_delta_digest(p integer,t text,a text) returns text
language plpgsql stable strict set search_path=pg_catalog,public,pg_temp as $$
declare page record; seal bytea:=sha256(convert_to(jsonb_build_array(p,t,a)::text,'UTF8'));
begin
    for page in
        select d.stream_id,d.sequence_no,d.page_no,d.received_day,d.digest,
               sha256(convert_to(coalesce(d.payload,x.payload),'UTF8')) actual
        from task_source_checkpoint s join task_projection_delta d using(stream_id)
        left join task_delta_detail x using(stream_id,sequence_no,page_no,received_day,digest)
        where s.project=p and s.tenant_ref=t and s.app=a
        order by d.stream_id,d.sequence_no,d.page_no
    loop
        if page.actual is distinct from decode(page.digest,'hex') then raise exception 'RECOVERY_DELTA_GAP'; end if;
        seal:=sha256(seal||uuid_send(page.stream_id)||int8send(page.sequence_no)||int4send(page.page_no)
              ||coalesce(date_send(page.received_day),date_send('-infinity'::date))||page.actual);
    end loop;
    return encode(seal,'hex');
end $$;
revoke all on function recovery_delta_digest(integer,text,text) from public;

create function guard_recovery_delta() returns trigger language plpgsql security definer
set search_path=pg_catalog,public,pg_temp as $$
begin
    -- 仅用于隔离还原实例。禁止在校验与可见性切换之间并发恢复分区。
    lock table task_source_checkpoint,task_projection_delta,task_delta_detail in share mode;
    if new.delta_digest is null then
        if exists(select from task_source_checkpoint s where s.project=new.project and s.tenant_ref=new.tenant_ref
           and s.app=new.app and (s.delta_required or exists(select from task_projection_delta d where d.stream_id=s.stream_id)))
           then raise exception 'RECOVERY_DELTA_REQUIRED'; end if;
    elsif new.delta_digest<>recovery_delta_digest(new.project,new.tenant_ref,new.app) then
        raise exception 'RECOVERY_DELTA_CHANGED';
    end if;
    if new.valid_until<=clock_timestamp() then raise exception 'RECOVERY_DENIED'; end if;
    return new;
end $$;
create trigger guard_recovery_delta before update of state on task_recovery
    for each row when(new.state='VERIFIED' and old.state<>'VERIFIED') execute function guard_recovery_delta();
