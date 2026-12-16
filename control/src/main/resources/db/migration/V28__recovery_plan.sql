create table recovery_plan (
 id uuid primary key default gen_random_uuid(),
 project int not null references project, workspace text not null,
 base_version int not null check(base_version>=0),
 samples int not null check(samples between 3 and 20),
 failures int not null check(failures between 1 and samples),
 cooldown int not null check(cooldown between 0 and 1440),
 monthly numeric(16,6) not null check(monthly>=0),
 actor text not null, created timestamptz not null default now(),
 reviewer text, reviewed timestamptz, decision text check(decision in ('APPROVED','REJECTED')),
 check(reviewer is null or actor!=reviewer)
);
comment on table recovery_plan is '按工作区和项目隔离的灰度恢复与月预算审批记录';
comment on column recovery_plan.id is '不可变申请编号';
comment on column recovery_plan.project is '项目';
comment on column recovery_plan.workspace is '运行环境，不由浏览器指定';
comment on column recovery_plan.base_version is '提交时生效版本，批准后加一';
comment on column recovery_plan.samples is '灰度判断所需最近终态数';
comment on column recovery_plan.failures is '触发回退的最小失败数';
comment on column recovery_plan.cooldown is '回退到下一次灰度之间的最短分钟数';
comment on column recovery_plan.monthly is '月度生成费用预警美元，零表示未配置';
comment on column recovery_plan.actor is '申请人';
comment on column recovery_plan.created is '提交时间';
comment on column recovery_plan.reviewer is '独立审批人';
comment on column recovery_plan.reviewed is '审批时间';
comment on column recovery_plan.decision is '审批结论，空值待审批';
create unique index recovery_history on recovery_plan(workspace,project,base_version) where decision='APPROVED';
create index recovery_pending on recovery_plan(workspace,project,created desc);
