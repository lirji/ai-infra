-- 明文接收人和原始凭据留在来源，平台只保留票号、请求与业务结单证据摘要。
create table task_delivery_link (
    project integer not null,
    task_id uuid not null,
    authority varchar(128) not null,
    receipt_ref varchar(128) not null,
    request_id uuid not null unique references task_request_link(request_id),
    evidence_digest text not null check(evidence_digest ~ '^[0-9a-f]{64}$'),
    primary key(project,authority,receipt_ref),
    foreign key(project,task_id) references task_identity(project,id)
);
comment on table task_delivery_link is '业务终态引用且匹配成功推理的独立送达依据';
comment on column task_delivery_link.project is '所属项目';
comment on column task_delivery_link.task_id is '工单唯一身份';
comment on column task_delivery_link.authority is '项目内独立送达来源';
comment on column task_delivery_link.receipt_ref is '独立来源下的稳定票号';
comment on column task_delivery_link.request_id is '已绑定原工单的网关请求';
comment on column task_delivery_link.evidence_digest is '覆盖作用域、轮次、操作、接收方与时间的结单依据';
