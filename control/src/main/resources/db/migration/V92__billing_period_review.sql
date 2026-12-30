-- 授权重建时即使业务修订号相同，也不能复用此前获批的账期。
alter table feature_grant add column cost_stamp uuid;
comment on column feature_grant.cost_stamp is '财务读取授权代际，重授即失效';
update feature_grant set cost_stamp=gen_random_uuid() where action='COST_READ';
create function rotate_cost_stamp() returns trigger language plpgsql as $$
begin
    if new.action<>'COST_READ' then
        new.cost_stamp:=null;
    elsif tg_op='INSERT' or (to_jsonb(new)-'cost_stamp') is distinct from (to_jsonb(old)-'cost_stamp') then
        new.cost_stamp:=gen_random_uuid();
    else
        new.cost_stamp:=old.cost_stamp;
    end if;
    return new;
end $$;
create trigger zz_rotate_cost_stamp before insert or update on feature_grant
    for each row execute function rotate_cost_stamp();

-- 只接受受控复核端提供的最小独立主体数。跨版本、互补分组和历史披露也需纳入复核。
create table task_value_review (
    receipt uuid primary key,
    cost_stamp uuid not null,
    snapshot_digest bytea not null check(octet_length(snapshot_digest)=32),
    min_subjects integer not null check(min_subjects>=0),
    difference_safe boolean not null,
    valid_until timestamptz not null,
    revoked_at timestamptz,
    unique(cost_stamp,snapshot_digest)
);
comment on table task_value_review is '财务固定账期的独立隐私复核，缺失或未通过不可读';
comment on column task_value_review.receipt is '独立复核凭据编号';
comment on column task_value_review.cost_stamp is '限定主体、项目和应用的财务授权代际';
comment on column task_value_review.snapshot_digest is '含账期、版本和汇总正文的快照摘要';
comment on column task_value_review.min_subjects is '披露分组中最少的独立主体数，不使用任务数替代';
comment on column task_value_review.difference_safe is '历史及互补分组差分复核通过';
comment on column task_value_review.valid_until is '复核有效期上界，不含';
comment on column task_value_review.revoked_at is '撤销时刻，非空立即停读';

create function task_value_digest(s task_value_snapshot) returns bytea language sql stable as $$
    select sha256(convert_to((to_jsonb(s)-'created_at')::text,'UTF8'))
$$;
