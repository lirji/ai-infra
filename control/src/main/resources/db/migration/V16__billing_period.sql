-- 汇总在明细分页前完成。缺一侧金额或存在待核用量时，不给出可结算差额。
create view billing_period as
select project,span,date_trunc(span,billed::timestamp)::date period,
 count(*) lines,sum(estimate) estimate,sum(usd) invoice,
 count(*) filter(where status!='MATCH') exceptions,
 count(*) filter(where status='INCOMPLETE') incomplete,
 count(*) filter(where status='DIFFERENCE') differences,
 count(*) filter(where usd is null) missing_invoice,
 count(*) filter(where estimate is null) missing_estimate,
 coalesce(sum(unresolved),0) unresolved,
 case when bool_and(status!='INCOMPLETE') then sum(delta) end delta
from billing_compare cross join (values('day'),('week'),('month')) as windows(span)
group by 1,2,3;
comment on view billing_period is '项目 UTC 周期全量对账，金额为已知部分，差额仅在材料完整时计算';
comment on column billing_period.period is 'UTC 起始日，周一为一周起点';
comment on column billing_period.exceptions is '不完整及金额不一致的明细数，差额抵消仍计异常';
comment on column billing_period.unresolved is '未确定用量的请求数';
