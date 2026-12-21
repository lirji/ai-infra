-- 摘要仅用于一致性诊断，不作为支付凭证、授权判断或数据修复依据。
alter table ledger_day add column signature jsonb,add column usage_reference usage_measures;
comment on column ledger_day.signature is '五类来源在本项目本日期的数量与无序校验和，不含明细';
comment on column ledger_day.usage_reference is '重建账期时从原始用量独立计算的日汇总校验值';

create function ledger_signature(p int,d date) returns jsonb language sql stable set datestyle='ISO, YMD' as $$
    select jsonb_build_object(
        'usage',(select array[count(*),coalesce(sum(hashtextextended(row_to_json(t)::text,0)),0)]
          from (select id,project,revision,outcome,input_tokens,output_tokens,cached_tokens,estimated_usd,d as billed
            from effective_usage where project=p and d<>'-infinity'
              and created>=d::timestamp at time zone 'UTC' and created<(d+1)::timestamp at time zone 'UTC'
            union all
            select id,project,revision,outcome,input_tokens,output_tokens,cached_tokens,estimated_usd,d
            from effective_usage where project=p and d='-infinity' and created is null) t),
        'holds',(select array[count(*),coalesce(sum(hashtextextended(row_to_json(t)::text,0)),0)]
          from (select id,project,held_usd,closed,used,budget,d as billed
            from reservation where project=p and started>=d::timestamp at time zone 'UTC'
              and started<(d+1)::timestamp at time zone 'UTC') t),
        'reviews',(select array[count(*),coalesce(sum(hashtextextended(row_to_json(t)::text,0)),0)]
          from (select id,project,usd from charge_review where project=p and approved>=d::timestamp at time zone 'UTC'
              and approved<(d+1)::timestamp at time zone 'UTC') t),
        'invoices',(select array[count(*),coalesce(sum(hashtextextended(row_to_json(t)::text,0)),0)]
          from (select project,billed,model,kind,usd from invoice_line where project=p and billed=d) t),
        'embedding',(select array[count(*),coalesce(sum(hashtextextended(row_to_json(t)::text,0)),0)]
          from (select project,billed,model,tokens,unresolved from embedding_day where project=p and billed=d) t)
    )
$$;

-- 和费用日报在同一事务发布。期间任何新的写入都会留下待处理版本，读端从明细补齐。
create function stamp_ledger_signature() returns trigger language plpgsql as $$
begin
    if new.refreshed is not null then
        new.signature:=ledger_signature(new.project,new.billed);
        new.usage_reference:=measure_usage(new.project,new.billed);
    else
        new.signature:=null;
        new.usage_reference:=null;
    end if;
    return new;
end $$;
create trigger ledger_signature before update of refreshed on ledger_day
    for each row execute function stamp_ledger_signature();
update ledger_day set refreshed=null where refreshed is not null;

-- 深度核验还检查被意外删除的分区、缓存内容与原始金额。普通采样仅重算尚未发布的日期。
create function ledger_fingerprint(deep_check boolean default false) returns jsonb language sql stable as $$
    with days as materialized (
        select s.project,s.billed,s.ready,l.signature saved,l.usage_reference,
               case when s.ready and l.signature is not null and not deep_check then l.signature
                    else ledger_signature(s.project,s.billed) end proof
        from ledger_state s join ledger_day l using(project,billed)
    ), sources as (
        select name,coalesce(sum((proof->name->>0)::bigint),0) n,
               coalesce(sum((proof->name->>1)::numeric),0) checksum,
               max(billed) filter(where (proof->name->>0)::bigint>0) last_day
        from unnest(array['usage','holds','reviews','invoices','embedding']) name left join days on true
        group by name
    ), drift as (
        select count(*) n from usage_day u left join days d using(project,billed)
        where u.measures is distinct from null and u.measures is distinct from
          case when d.ready and not deep_check and d.usage_reference is distinct from null then d.usage_reference
               else measure_usage(u.project,u.billed) end
    ), missing as (
        select project,billed from (
            select project,utc_billing_day(created) billed from usage_record
            union select project,utc_billing_day(started) from reservation
            union select project,utc_billing_day(approved) from charge_review
            union select project,billed from invoice_line
            union select project,billed from embedding_day
        ) x except select project,billed from days
    ), actual as (
        select c.* from ledger_projection c join days using(project,billed) where ready
    ), expected as (
        select c.* from days d cross join lateral calculate_ledger(d.project,d.billed) c where ready
    )
    select jsonb_object_agg(name,jsonb_build_array(n,checksum)) || jsonb_build_object(
        'watermark',jsonb_build_array((select version from policy),
              jsonb_agg(jsonb_build_array(n,last_day) order by name)),
        'drift',(select n from drift) + case when deep_check then
             (select count(*) from missing)
           + (select count(*) from days where ready and proof is distinct from saved)
           + (select count(*) from (
                (table actual except all table expected) union all (table expected except all table actual)
             ) delta)
        else 0 end)
    from sources
$$;
