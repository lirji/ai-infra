create table release_transition (
 project integer not null,
 revision bigint not null,
 previous_revision bigint not null,
 baseline bigint not null,
 deployment uuid not null,
 kind text not null check(kind in ('DIRECT','CANARY','PROMOTE','ROLLBACK','SWITCH')),
 idem uuid not null,
 review_run uuid,
 evidence_digest text,
 created timestamptz not null default clock_timestamp(),
 primary key(project,revision),
 unique(project,idem),
 foreign key(project,revision) references route_revision(project,revision),
 foreign key(project,previous_revision) references route_revision(project,revision),
 foreign key(project,baseline) references route_revision(project,revision),
 foreign key(project,deployment) references deployment(project,id),
 check(revision=previous_revision+1 and baseline<=previous_revision)
);
comment on table release_transition is '手工路由变更及其提交时的业务证明，自动回退不依赖本表';
comment on column release_transition.project is '目标项目';
comment on column release_transition.revision is '生效修订';
comment on column release_transition.previous_revision is '提交前路由修订';
comment on column release_transition.baseline is '稳定路由基线';
comment on column release_transition.deployment is '本次目标部署';
comment on column release_transition.kind is '直接发布、灰度、转全量、撤回或换目标';
comment on column release_transition.idem is '原发布幂等号';
comment on column release_transition.review_run is '提交时最近的同目标正式评测编号';
comment on column release_transition.evidence_digest is '当次正式评测摘要的 SHA256';
comment on column release_transition.created is '记录变更时间';
