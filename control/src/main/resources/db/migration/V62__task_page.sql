create table task_page (
    token uuid primary key default gen_random_uuid(),
    project integer not null references project(id) on delete cascade,
    scope jsonb not null,
    watermark bigint not null,
    position bigint not null,
    last_id uuid not null,
    expires_at timestamptz not null
);
comment on table task_page is '短时任务查询游标，读取时重新核验授权';
comment on column task_page.token is '随机不可预测的分页句柄';
comment on column task_page.project is '作用域所属项目';
comment on column task_page.scope is '主体、租户、应用、授权代次与筛选条件';
comment on column task_page.watermark is '首屏可见的最大投影修订';
comment on column task_page.position is '末行创建秒或步骤数组顺序';
comment on column task_page.last_id is '末行任务号';
comment on column task_page.expires_at is '首屏起算的最晚读取时刻';
create index task_page_expiration on task_page(expires_at);
create index task_page_watermark on task_timeline(project, revision desc);
