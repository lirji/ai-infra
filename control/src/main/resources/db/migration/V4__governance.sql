alter table fleet drop constraint fleet_strategy_check;
alter table fleet add constraint fleet_strategy_check check(strategy in ('round','least','prefix','adaptive'));
alter table fleet add column daily_usd numeric(12,7) not null default 0 check(daily_usd>=0);
comment on column fleet.daily_usd is 'OpenAI 每日美元估算上限，UTC 换日，0 表示不限制';
alter table reservation add column held_usd numeric(12,7) check (held_usd>0);
comment on column reservation.held_usd is 'OpenAI 出站前按未缓存输入和最大输出估算的美元预留';
alter table usage_record add column trace_id varchar(32),
    add column queue_ms int check(queue_ms>=0), add column admission_ms int check(admission_ms>=0),
    add column header_ms int check(header_ms>=0), add column upstream_status int,
    add column replica int check(replica between 1 and 3), add column strategy text;
comment on column usage_record.trace_id is 'W3C 链路编号，非请求幂等键';
comment on column usage_record.queue_ms is '网关等待执行名额的毫秒数';
comment on column usage_record.admission_ms is '预留配额所用毫秒数';
comment on column usage_record.header_ms is '从出站到收到上游响应头的毫秒数';
comment on column usage_record.upstream_status is '实际收到的上游 HTTP 状态码';
comment on column usage_record.replica is '模拟模型实际副本编号';
comment on column usage_record.strategy is '出站使用的路由策略';
create index usage_trace on usage_record(project,trace_id) where trace_id is not null;

-- 预留与终态在同一视图中择一计入。跨午夜请求以授予时间归属，旧记录按接收时间。
create view openai_daily as
select project,coalesce(sum(estimated_usd),0) settled_usd,
       coalesce(sum(held_usd) filter(where estimated_usd is null),0) pending_usd,
       count(*) filter(where estimated_usd is null) pending_calls
from (
    select r.project,r.held_usd,u.estimated_usd from reservation r
    left join usage_estimate u on u.project=r.project and u.id=r.id
    where r.held_usd is not null and r.started>=date_trunc('day',statement_timestamp(),'UTC')
    union all
    select u.project,null,u.estimated_usd from usage_estimate u
    where u.provider='openai' and u.created>=date_trunc('day',statement_timestamp(),'UTC')
      and not exists(select 1 from reservation r where r.id=u.id and r.held_usd is not null)
) entries group by project;
comment on view openai_daily is '按项目汇总 UTC 当天 OpenAI 已估算与待核对预留';
