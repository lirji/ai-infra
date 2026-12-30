-- 独立受限接收端。交付方只有逐段提交权，不提供订单或正文查询。
begin;
create schema refund_sink;
revoke all on schema refund_sink from public;
set local search_path=refund_sink,pg_catalog;
-- 只处理按支付时间、台北时区计日的测试店制度。同一范围内有效期不允许交叠。
create table policy_rule(
    id uuid primary key,
    tenant text not null check(btrim(tenant)<>''),
    partition_ref text not null check(btrim(partition_ref)<>''),
    scope_digest text not null check(scope_digest ~ '^[0-9a-f]{64}$'),
    version text not null check(btrim(version)<>''),
    valid_from bigint not null check(valid_from>=0),
    valid_to bigint not null check(valid_to>valid_from),
    source_digest text not null check(source_digest ~ '^[0-9a-f]{64}$'),
    author name not null default session_user,
    reviewer name,
    withdrawn timestamptz,
    unique(tenant,partition_ref,scope_digest,version),
    check(author<>reviewer)
);
comment on table policy_rule is '仅适用于支付时间及 Asia/Taipei 自然日的制度草稿，双人核验后启用';
comment on column policy_rule.id is '原件登记编号';
comment on column policy_rule.tenant is '所属租户';
comment on column policy_rule.partition_ref is '知识分区';
comment on column policy_rule.scope_digest is '制度、主体、品类、条件和授权视图的组合摘要';
comment on column policy_rule.version is '不可复用的制度版号';
comment on column policy_rule.valid_from is '支付时间起点，含本秒';
comment on column policy_rule.valid_to is '支付时间终点，不含本秒';
comment on column policy_rule.source_digest is '完整制度、例外和原文定位的规范摘要';
comment on column policy_rule.author is '草稿创建登录';
comment on column policy_rule.reviewer is '独立审批登录，空值表示未批准';
comment on column policy_rule.withdrawn is '永久撤回时刻';

create function review_policy(ref uuid,pin text) returns boolean language plpgsql security definer
set search_path=pg_catalog,refund_sink,pg_temp as $$
declare r policy_rule;
begin
    -- 低频审核串行检查同一时段，避免两个并发审批各自看不到另一个候选。
    if current_setting('transaction_isolation')<>'read committed' then return false; end if;
    lock table policy_rule in share row exclusive mode;
    select * into r from policy_rule where id=ref and source_digest=pin and author<>session_user and withdrawn is null;
    if not found then return false; end if;
    if r.reviewer is not null then return r.reviewer=session_user; end if;
    if exists(select from policy_rule p where p.tenant=r.tenant and p.partition_ref=r.partition_ref
              and p.scope_digest=r.scope_digest and p.reviewer is not null and p.withdrawn is null
              and p.valid_from<r.valid_to and r.valid_from<p.valid_to) then return false; end if;
    update policy_rule set reviewer=session_user where id=ref;
    return true;
end $$;

create function withdraw_policy(ref uuid) returns boolean language plpgsql security definer
set search_path=pg_catalog,refund_sink,pg_temp as $$
begin
    update policy_rule set withdrawn=coalesce(withdrawn,clock_timestamp()) where id=ref and reviewer=session_user;
    return found;
end $$;

create table approval(
    delivery text primary key check(length(delivery) between 1 and 128),
    sender name not null,
    author name not null,
    reviewer name not null default session_user,
    binding text not null check(binding ~ '^[0-9a-f]{64}$'),
    rule_id uuid not null references policy_rule,
    scope_digest text not null,
    paid_at bigint not null,
    rule_version text not null,
    parts text[] not null check(array_ndims(parts)=1 and array_lower(parts,1)=1 and cardinality(parts) between 1 and 3),
    expires timestamptz not null check(isfinite(expires)),
    revoked timestamptz,
    check(sender<>reviewer and sender<>author and reviewer<>author)
);
comment on table approval is '独立审核登记的完整分段清单，交付编号一次使用';
comment on column approval.delivery is '不可复用的交付编号';
comment on column approval.sender is '受限发送登录';
comment on column approval.author is '规则作者';
comment on column approval.reviewer is '审定登录';
comment on column approval.binding is '审批范围、订单、账本、规则和代际的规范摘要';
comment on column approval.rule_id is '不可变的原件登记编号';
comment on column approval.scope_digest is '当前订单核准的制度适用范围';
comment on column approval.paid_at is '订单权威支付时间，UTC 秒';
comment on column approval.rule_version is '核准的制度版本';
comment on column approval.parts is '按发送次序登记的规范段摘要';
comment on column approval.expires is '授权截止时间';
comment on column approval.revoked is '永久切断该交付的时间';

create table received(
    delivery text not null references approval,
    seq integer not null,
    proof text not null unique,
    bytes integer not null,
    accepted_at timestamptz not null default clock_timestamp(),
    primary key(delivery,seq)
);
comment on table received is '接收端消费记录，重复提交不增加字节数';
comment on column received.delivery is '原交付编号';
comment on column received.seq is '从一开始的连续段号';
comment on column received.proof is '已接收字节的摘要';
comment on column received.bytes is '实际接收字节数';
comment on column received.accepted_at is '接收方核实授权的时刻';

create function withdraw(ref text) returns boolean language plpgsql security definer
set search_path=pg_catalog,refund_sink,pg_temp as $$
begin
    update approval set revoked=coalesce(revoked,clock_timestamp()) where delivery=ref and reviewer=session_user;
    return found;
end $$;

create function accept_part(body bytea) returns text language plpgsql security definer
set search_path=pg_catalog,refund_sink,pg_temp as $$
declare packet jsonb; a approval; n integer; pin text; prior integer;
begin
    if body is null or octet_length(body) not between 1 and 65536 then return null; end if;
    packet:=convert_from(body,'UTF8')::jsonb;
    n:=(packet->>'sequence')::integer;
    pin:=encode(sha256(body),'hex');
    -- 等待撤销事务完成后才检查当前时刻，重投也不能穿越撤权。
    select * into a from approval where delivery=packet->>'deliveryRef' and sender=session_user for update;
    if not found or a.revoked is not null or a.expires<=clock_timestamp()
        or packet->>'authorization' is distinct from a.binding
        or packet->>'policyVersion' is distinct from a.rule_version
        or packet->'total' is distinct from to_jsonb(cardinality(a.parts))
        or n is null or n<1 or n>cardinality(a.parts) or a.parts[n] is distinct from pin
        then return null; end if;
    perform from policy_rule r where r.id=a.rule_id and r.scope_digest=a.scope_digest and r.version=a.rule_version
        and r.author=a.author and r.reviewer=a.reviewer and r.withdrawn is null
        and r.valid_from<=a.paid_at and a.paid_at<r.valid_to for share;
    if not found or a.expires<=clock_timestamp() then return null; end if;
    select count(*) into prior from received where delivery=a.delivery;
    if n>prior+1 then return null; end if;
    if n=prior+1 then
        insert into received(delivery,seq,proof,bytes) values(a.delivery,n,pin,octet_length(body));
    end if;
    return pin;
end $$;
-- 丢响应时按原审批绑定查单。撤权后仅允许原发送方核账，不返回正文或重放片段。
create function last_confirmed(ref text, binding_digest text) returns integer language sql stable security definer
set search_path=pg_catalog,refund_sink,pg_temp as $$
    select count(r.seq)::integer from approval a left join received r on r.delivery=a.delivery
    where a.delivery=ref and a.binding=binding_digest and a.sender=session_user group by a.delivery
$$;
revoke all on all functions in schema refund_sink from public;
commit;
