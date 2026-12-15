create extension if not exists vector;
create table if not exists embedding_catalog (
 digest text primary key, features vector(512) not null
);
comment on table embedding_catalog is '公开校准语料的向量，供本地演练复用';
comment on column embedding_catalog.digest is '模型、维度与原文摘要';
comment on column embedding_catalog.features is 'OpenAI 文本向量';
create table if not exists vector_policy (
 model text primary key, cutoff double precision not null check(cutoff between 0.5 and 1),
 report jsonb not null, calibrated timestamptz not null default now()
);
comment on table vector_policy is '经留出集验证的阈值';
comment on column vector_policy.model is '模型与维度版本';
comment on column vector_policy.cutoff is '最低余弦相似度';
comment on column vector_policy.report is '校准与留出集统计';
comment on column vector_policy.calibrated is '生效时间';
create table if not exists vector_answer (
 scope text not null, digest text not null, features vector(512) not null, payload bytea not null,
 expires timestamptz not null,primary key(scope,digest)
);
comment on table vector_answer is '按项目密钥模型版本隔离的短时向量回答';
comment on column vector_answer.scope is '授权及生成参数的摘要';
comment on column vector_answer.digest is '输入向量索引摘要';
comment on column vector_answer.features is '用于余弦检索的向量';
comment on column vector_answer.payload is '经认证加密的回答和计量快照';
comment on column vector_answer.expires is '五分钟有效期';
create index if not exists vector_ttl on vector_answer(expires);
create table if not exists embedding_usage (
 request_id uuid primary key, project int not null, started timestamptz not null default now(),tokens int, reserved int not null
);
comment on table embedding_usage is '嵌入独立用量，空值保留未知预算';
comment on column embedding_usage.request_id is '关联请求标识';
comment on column embedding_usage.project is '项目编号，零代表校准';
comment on column embedding_usage.started is '预留时间';
comment on column embedding_usage.tokens is '上游返回的实际输入量';
comment on column embedding_usage.reserved is '按字节保守预留的输入量';
create table if not exists conversation_memory (
 id uuid primary key, scope text not null, features vector(512) not null, payload bytea not null, expires timestamptz not null default now()+interval '7 days'
);
create index if not exists memory_scope on conversation_memory(scope,expires);
comment on table conversation_memory is '用户明确保存的七天会话摘要';
comment on column conversation_memory.id is '随机记录编号';
comment on column conversation_memory.scope is '项目、密钥及向量版本的摘要';
comment on column conversation_memory.features is '检索向量';
comment on column conversation_memory.payload is '绑定范围与编号的认证密文';
comment on column conversation_memory.expires is '失效时间';
create table if not exists context_state(
 scope text primary key,owner text not null,revision bigint not null,payload bytea not null,expires timestamptz not null);
comment on table context_state is '显式选择的会话压缩与结构化记忆';
comment on column context_state.scope is '密钥和会话摘要';
comment on column context_state.owner is '密钥隔离域';
comment on column context_state.revision is '并发写入版本';
comment on column context_state.payload is '认证加密的摘要与偏好';
comment on column context_state.expires is '最长保留到密钥过期';
create index if not exists context_owner on context_state(owner,expires);
