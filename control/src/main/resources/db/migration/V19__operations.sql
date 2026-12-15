-- 只展示可完整分摊的已关账账组，不用平均值猜测单笔费用。
create view charge_group as
select b.project,b.billed,b.model,i.digest,i.usd-coalesce(b.estimate,0) residual,
 jsonb_agg(jsonb_build_object('id',s.id,'cap',s.pending::text) order by s.id)::text entries
from billing_compare b join invoice_line i using(project,billed,model,kind)
join spend_line s using(project,billed,model)
where b.kind='chat' and b.unresolved>1 and s.estimated_usd is null
 and b.billed<(now() at time zone 'UTC')::date
group by b.project,b.billed,b.model,b.unresolved,b.estimate,i.usd,i.digest
having count(*)=b.unresolved and bool_and(s.outcome='FAILED' and s.pending is not null)
 and i.usd-coalesce(b.estimate,0) between 0 and sum(s.pending);
comment on view charge_group is '仅限全部失败且总差额可核实的同模型同日多笔费用';
alter table batch_cipher add column work_units bigint not null default 0;
comment on column batch_cipher.work_units is '按待处理输入字节与输出预算计算的调度单位';
create table quality_case(
 id bigint generated always as identity primary key,project int not null references project,
 question text not null,expected text not null,active boolean not null default true,unique(project,question));
comment on table quality_case is '在线维护的公开回归题，留出题单独冻结';
comment on column quality_case.id is '题号';
comment on column quality_case.project is '项目';
comment on column quality_case.question is '公开问题';
comment on column quality_case.expected is '严格 JSON 参考答案';
comment on column quality_case.active is '是否纳入下一次快照';
create table quality_job(
 id bigint generated always as identity primary key,project int not null references project,
 created timestamptz not null default now(),state text not null default 'queued',
 cases jsonb not null,report jsonb,finished timestamptz);
create unique index quality_active on quality_job(project) where state in ('queued','running');
comment on table quality_job is '可追溯的真实模型评测，异常退出禁止自动重投';
comment on column quality_job.id is '任务号';
comment on column quality_job.project is '项目';
comment on column quality_job.created is '入队时间';
comment on column quality_job.state is 'queued running passed blocked error';
comment on column quality_job.cases is '提交时题库快照';
comment on column quality_job.report is '逐题判定及请求号';
comment on column quality_job.finished is '完成时间';
