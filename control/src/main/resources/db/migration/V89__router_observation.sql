-- 旧决策没有观察结果，不可补推为不合格或零费用。
alter table decision_log add column shadow_observation jsonb;
comment on column decision_log.shadow_observation is '影子选路首因、模型对及价卡摘要；缺失表示未采集';
alter table decision_log add constraint decision_shadow_contract check (
    shadow_observation is null or (
        jsonb_typeof(shadow_observation)='object'
        and shadow_observation ?& array['first','pair','prices','automatic','reserved','featureVersion','artifact','suggestion']
        and shadow_observation->>'first' in ('eligible','fixed','reserved','missing','expired','pair','mode',
                                               'policy','unpriced','context','risk','category')
        and (shadow_observation->>'first'='eligible')=(shadow_observation->>'suggestion' is not null)
        and shadow_observation->>'prices' ~ '^[0-9a-f]{64}$'
        and shadow_observation->>'pair' ~ '^[0-9a-f]{64}$'
    ) is true
);

-- 仅供独立计量复核角色按项目、节点和窗口提取。保留无读数的决策，单列缺采与未知金额。
create view route_observation as
select d.project,d.id,d.node,d.created,d.policy,d.model,d.route_revision,d.shadow_observation,
       u.id is not null as metered,u.input_tokens,u.output_tokens,
       case when u.estimated_usd is not null then round(u.estimated_usd*1000000000) end as known_nano
from decision_log d left join effective_usage u on u.project=d.project and u.id=d.id;
comment on view route_observation is '受限逐决策对账，首因分母与计量分母分开，不含请求正文和密钥';
revoke all on route_observation from public;
