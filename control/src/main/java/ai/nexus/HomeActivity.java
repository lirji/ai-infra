package ai.nexus;

import java.math.BigDecimal;
import java.util.Date;
import java.util.List;
import java.util.UUID;

/** 首页固定用量投影。价格保留十进制，时间通过与普通 JDBC 查询一致的毫秒格式输出。 */
record HomeActivity(List<Request> usage,Totals totals) {
    record Request(UUID id,int project,UUID key_id,long revision,String outcome,Integer input_tokens,
                   Integer output_tokens,Long duration_ms,Long first_ms,Date created,Integer cached_tokens,
                   String provider,String model,BigDecimal estimated_usd,BigDecimal cursor_us,String trace_id,
                   Integer queue_ms,Integer admission_ms,Integer header_ms,Integer upstream_status,Integer replica,String strategy) {}
    record Totals(BigDecimal requests,BigDecimal success,BigDecimal unknown,BigDecimal tokens,BigDecimal ttft,
                  BigDecimal openai_requests,BigDecimal priced_requests,BigDecimal estimated_usd,BigDecimal cached_tokens,
                  BigDecimal priced_input) {}
}
