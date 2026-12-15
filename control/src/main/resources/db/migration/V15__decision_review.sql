alter table decision_log add column similarity double precision,add column threshold double precision,
 add column topic_hash text,add column rejected_by text;
comment on column decision_log.similarity is '命中的余弦相似度，非向量命中为空';
comment on column decision_log.threshold is '实际应用的向量阈值';
comment on column decision_log.topic_hash is '按项目和密钥隔离的主题簇标识，不含正文';
comment on column decision_log.rejected_by is '人工标记误命中的操作人';
create index decision_review on decision_log(project,created desc) where similarity is not null;
