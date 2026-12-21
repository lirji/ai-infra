-- 令牌异常只依赖同模型前 100 次。日内已凑足样本的条目直接判定，跨日边界留给读时合并。
create table ledger_sample(
    project int not null,
    billed date not null,
    id uuid not null,
    model text not null,
    created timestamptz not null,
    tokens bigint not null,
    needs_history boolean not null,
    usual numeric,
    primary key(project,billed,id),
    foreign key(project,billed) references ledger_day on delete cascade
);
comment on table ledger_sample is '异常检测每日首尾样本与日内异常，不含任何提示词或响应';
comment on column ledger_sample.project is '项目编号';
comment on column ledger_sample.billed is '用量接收 UTC 日';
comment on column ledger_sample.id is '原始请求编号，用于并列排序';
comment on column ledger_sample.model is '模型名称';
comment on column ledger_sample.created is '用量接收时间';
comment on column ledger_sample.tokens is '输入输出令牌总量';
comment on column ledger_sample.needs_history is '日内前序记录不足百条，需结合前一日或更早的尾部样本';
comment on column ledger_sample.usual is '日内判定为异常时的基线均值，正常或尚待判定时为空';

create function token_window(p int,d date,cutoff timestamptz default '-infinity')
returns setof ledger_sample language sql stable rows 250 as $$
    with history as (
        select u.id,m.model,u.created,u.input_tokens::bigint+u.output_tokens tokens
        from usage_record u join route_revision r using(project,revision) join deployment m on m.id=r.deployment
        where u.project=p and u.created>=d::timestamp at time zone 'UTC'
          and u.created<(d+1)::timestamp at time zone 'UTC' and u.created>cutoff
          and u.input_tokens is not null and u.output_tokens is not null
    ), samples as (
        select id,model,created,tokens,avg(tokens) over w baseline,stddev_samp(tokens) over w deviation,
            count(*) over w n,row_number() over(partition by model order by created desc,id desc) tail
        from history window w as (partition by model order by created,id rows between 100 preceding and 1 preceding)
    ), retained as materialized (
        select id,model,created,tokens,n<100 needs_history,tail<=100 at_end,
               case when n=100 and tokens>greatest(2*baseline,baseline+3*deviation) then round(baseline) end usual
        from samples
    )
    select p,d,id,model,created,tokens,needs_history,usual from retained where needs_history or at_end
    union all
    (select p,d,id,model,created,tokens,false,usual from retained
     where not needs_history and not at_end and usual is not null order by created desc,id limit 50)
$$;

create function refresh_token_window() returns trigger language plpgsql as $$
begin
    delete from ledger_sample where project=new.project and billed=new.billed;
    insert into ledger_sample select * from token_window(new.project,new.billed);
    return null;
end $$;
create trigger refresh_token_window after update of refreshed on ledger_day
    for each row when(new.refreshed is not null) execute function refresh_token_window();
update ledger_day set refreshed=null where refreshed is not null;

-- 切掉首日窗口之前的记录后重新计算整个首日，第二日则使用截取后的精确前缀。
create function token_anomalies(p int,cutoff timestamptz)
returns table(id uuid,model text,created timestamptz,tokens bigint,usual numeric) language sql stable as $$
    with days as materialized (
        select billed,ready and billed>utc_billing_day(cutoff) usable
        from ledger_state where project=p and billed>=utc_billing_day(cutoff)
    ), retained as (
        select s.id,s.model,s.created,s.tokens,s.needs_history,s.usual
        from ledger_sample s join days using(billed)
        where project=p and billed>utc_billing_day(cutoff) and usable
        union all
        select s.id,s.model,s.created,s.tokens,s.needs_history,s.usual
        from (select billed from days where not usable) d cross join lateral token_window(p,d.billed,cutoff) s
    ), joined as (
        select id,model,created,tokens,needs_history,usual,
            avg(tokens) over w baseline,stddev_samp(tokens) over w deviation,count(*) over w n
        from retained window w as (partition by model order by created,id rows between 100 preceding and 1 preceding)
    )
    select id,model,created,tokens,coalesce(usual,round(baseline))
    from joined
    where usual is not null or (needs_history and n>=20 and tokens>greatest(2*baseline,baseline+3*deviation))
    order by created desc,id limit 50
$$;
