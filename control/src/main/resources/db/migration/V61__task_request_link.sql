-- 同一网关计量库的请求号全局唯一，窗口及应用不参与唯一键。
create table task_request_link (
    request_id uuid primary key,
    project integer not null,
    task_id uuid not null,
    attempt bigint not null check(attempt>0),
    foreign key(project,task_id) references task_identity(project,id)
);
comment on table task_request_link is '跨快照不可变的请求归属，沿用本库网关计量域';
comment on column task_request_link.request_id is '网关请求号';
comment on column task_request_link.project is '请求所属项目';
comment on column task_request_link.task_id is '唯一业务任务';
comment on column task_request_link.attempt is '原业务尝试序号';
create index task_request_owner on task_request_link(project,task_id);

-- 只回填旧时间线中有独立请求号的步骤。跨任务异值阻断迁移，由来源先行核账。
insert into task_request_link(request_id,project,task_id,attempt)
select distinct (s->'refs'->>'requestId')::uuid,v.project,v.task_id,(s->>'attempt')::bigint
from task_timeline v cross join lateral jsonb_array_elements(v.steps) s
where s->>'kind' in ('INFERENCE','SUMMARY') and s->'refs'->>'requestId' is not null;
