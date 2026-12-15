create table evaluation_case (
    dataset text not null,
    code text not null,
    title text not null,
    prompt text not null,
    expected text not null,
    primary key(dataset,code)
);
comment on table evaluation_case is '固定版本的合成评测数据，不收集用户问题';
comment on column evaluation_case.dataset is '数据集与版本';
comment on column evaluation_case.code is '样本编号';
comment on column evaluation_case.title is '评分项名称';
comment on column evaluation_case.prompt is '固定合成输入';
comment on column evaluation_case.expected is '基准字符串';
insert into evaluation_case values
 ('mock-format-v1','contains','包含模型名称','请显示名称','NexusAI'),
 ('mock-format-v1','ending','完整结束标点','请输出完整句子','。'),
 ('mock-format-v1','prefix','中文问候开头','请问好','你好，'),
 ('openai-ok-v1','exact','精确回复 OK','请只回复 OK','OK');

create table evaluation_sample (
    run_id uuid not null,
    project integer not null references project,
    dataset text not null,
    code text not null,
    variant text not null,
    passed boolean not null,
    duration_ms bigint not null check(duration_ms>=0),
    request_id uuid unique references usage_record,
    created timestamptz not null default now(),
    primary key(project,run_id,variant,code),
    foreign key(dataset,code) references evaluation_case
);
comment on table evaluation_sample is '项目评测结果，仅保存判定和耗时';
comment on column evaluation_sample.run_id is '同轮对比编号';
comment on column evaluation_sample.project is '可见项目';
comment on column evaluation_sample.dataset is '数据集版本';
comment on column evaluation_sample.code is '样本编号';
comment on column evaluation_sample.variant is '模型或模拟输出限制';
comment on column evaluation_sample.passed is '是否通过评分项';
comment on column evaluation_sample.duration_ms is '端到端毫秒';
comment on column evaluation_sample.request_id is '真实渠道请求编号，模拟实验为空';
comment on column evaluation_sample.created is '评测入库时间';
create index evaluation_recent on evaluation_sample(project,created desc);
