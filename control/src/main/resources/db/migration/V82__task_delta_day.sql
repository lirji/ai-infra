-- 旧行保留原位，新来源可将大字段按首次接收的 UTC 日隔离。全局页键与事件键均不引入日期。
alter table task_source_checkpoint add column daily_delta boolean not null default false check(not daily_delta or delta_required);
comment on column task_source_checkpoint.daily_delta is '新接收增量是否使用预建的日分区';
alter table task_projection_delta alter column payload drop not null,
    add column received_day date,
    add check ((payload is null)=(received_day is not null)),
    add unique(stream_id,sequence_no,page_no,received_day,digest);
comment on column task_projection_delta.received_day is '首次接收的 UTC 日期，空表示原位存储';
create table task_delta_detail (
    received_day date not null,
    stream_id uuid not null,
    sequence_no bigint not null,
    page_no integer not null,
    digest text not null,
    payload text not null check(octet_length(payload) between 1 and 8388608),
    primary key(received_day,stream_id,sequence_no,page_no),
    foreign key(stream_id,sequence_no,page_no,received_day,digest)
        references task_projection_delta(stream_id,sequence_no,page_no,received_day,digest),
    check(digest=encode(sha256(convert_to(payload,'UTF8')),'hex'))
) partition by range(received_day);
comment on table task_delta_detail is '按入库日分区的逐页步骤详情，无默认分区';
comment on column task_delta_detail.received_day is '首次接收的 UTC 日期';
comment on column task_delta_detail.stream_id is '来源代际';
comment on column task_delta_detail.sequence_no is '批次序号';
comment on column task_delta_detail.page_no is '全局页号';
comment on column task_delta_detail.digest is '独立固定的页增量摘要';
comment on column task_delta_detail.payload is '供恢复使用的规范化变更';

-- 原页重投只核对既有内容，不允许凭新日期绕过旧页缺失、篡改或隔离。
create function save_task_delta(s uuid,b bigint,p integer,data text,h text) returns integer
language plpgsql as $$
declare day_key date;
begin
    select case when daily_delta then (statement_timestamp() at time zone 'UTC')::date end
      into strict day_key from task_source_checkpoint where stream_id=s and delta_required for share;
    insert into task_projection_delta(stream_id,sequence_no,page_no,payload,digest,received_day)
        values(s,b,p,case when day_key is null then data end,h,day_key)
        on conflict(stream_id,sequence_no,page_no) do nothing;
    if not found then
        return (select count(*)::integer from task_projection_delta d
          left join task_delta_detail x using(received_day,stream_id,sequence_no,page_no,digest)
          where d.stream_id=s and d.sequence_no=b and d.page_no=p and d.digest=h and coalesce(d.payload,x.payload)=data);
    end if;
    if day_key is not null then
        insert into task_delta_detail values(day_key,s,b,p,h,data);
    end if;
    return 1;
end $$;
revoke all on function save_task_delta(uuid,bigint,integer,text,text) from public;

create index task_delta_day_order on task_projection_delta(received_day,stream_id,sequence_no,page_no)
    where received_day is not null;
-- 按全局收据顺序逐页重算。使用固定宽度字段滚动摘要，避免将整天详情合并到单个值中。
create function task_delta_manifest(day_key date) returns text language plpgsql stable strict as $$
declare r record; seal bytea:=sha256(date_send(day_key)); pages bigint:=0;
begin
    for r in select d.stream_id,d.sequence_no,d.page_no,d.digest,sha256(convert_to(x.payload,'UTF8')) as actual
        from task_projection_delta d left join task_delta_detail x using(received_day,stream_id,sequence_no,page_no,digest)
        where d.received_day=day_key order by d.stream_id,d.sequence_no,d.page_no
    loop
        if r.actual is distinct from decode(r.digest,'hex') then raise exception 'TASK_DELTA_INCOMPLETE'; end if;
        pages:=pages+1;
        seal:=sha256(seal||uuid_send(r.stream_id)||int8send(r.sequence_no)||int4send(r.page_no)||r.actual);
    end loop;
    if pages=0 or pages<>(select count(*) from task_delta_detail where received_day=day_key)
        then raise exception 'TASK_DELTA_INCOMPLETE'; end if;
    return pages::text||'/'||encode(seal,'hex');
end $$;
revoke all on function task_delta_manifest(date) from public;
