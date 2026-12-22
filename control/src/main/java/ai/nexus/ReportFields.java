package ai.nexus;

import java.util.*;

/** 数据库事务提交后再做 JSON 解析，避免大报表组装占用连接。这里不接触会话或持久层。 */
final class ReportFields {
    private static final com.fasterxml.jackson.databind.ObjectMapper JSON=new com.fasterxml.jackson.databind.ObjectMapper();
    private static final com.fasterxml.jackson.databind.ObjectReader BILLING=JSON.readerFor(
          new com.fasterxml.jackson.core.type.TypeReference<Map<String,Object>>() {})
          .with(com.fasterxml.jackson.databind.DeserializationFeature.USE_BIG_DECIMAL_FOR_FLOATS);

    /** 从同一个聚合结果提取全部账务区块，金额按十进制传递。 */
    static Map<String,Object> billing(ReportingService.BillingRows rows){
        try{
            Map<String,Object> result=BILLING.readValue(rows.summary());
            result.put("accepted",rows.accepted());
            result.put("anomalies",rows.anomalies());
            return result;
        }catch(java.io.IOException invalid){
            throw new IllegalStateException("账务汇总无法解析",invalid);
        }
    }

    /** 保留原始时间精度和空字段。 */
    static ReportingService.WorkspaceSnapshot home(ReportingService.HomeRows rows){
        var route=rows.route();
        try{
            var activity=JSON.readValue((String)route.remove("activity"),HomeActivity.class);
            return new ReportingService.WorkspaceSnapshot(List.of(),Map.of("live",rows.real(),"enabled",System.getenv().getOrDefault("NEXUS_PROVIDER","mock"),
                "models",List.of(),"keys",List.of(),"history",List.of(route),"policy",rows.policy(),
                "usage",activity.usage(),"totals",activity.totals()));
        }catch(java.io.IOException invalid){
            throw new IllegalStateException("工作区近期用量无法解析",invalid);
        }
    }
}
