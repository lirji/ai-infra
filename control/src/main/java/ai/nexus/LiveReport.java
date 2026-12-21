package ai.nexus;

import java.math.BigDecimal;
import java.util.Date;
import java.util.List;
import java.util.UUID;

/** 监控快照的稳定响应结构。保留毫秒时间、金额精度和无样本的空值。 */
public record LiveReport(List<Point> points,List<Lane> lanes,List<Pattern> patterns,List<Cluster> clusters,
                         List<Match> matches,Savings savings,List<Node> nodes) {
    record Point(Date bucket,BigDecimal service_ms,long calls,BigDecimal tokens,long errors,Long p95,Long ttft) {}
    record Lane(Integer priority,long batches,BigDecimal units,Long waiting,long running,Long failed,Long uncertain,long age) {}
    record Pattern(String node,String source,long calls,long errors,BigDecimal ms,BigDecimal saved) {}
    record Cluster(String cluster_id,String cache_task,long variants,long calls,long hits,BigDecimal similarity,
                   Double threshold,long blocked) {}
    record Match(UUID id,Date created,String model,String topic_hash,BigDecimal similarity,Double threshold,String rejected_by) {}
    record Savings(BigDecimal gross,BigDecimal tracked,BigDecimal cache_cost,long unknown_embeddings,long blocked,
                   BigDecimal embedding,Long unresolved) {}
    record Node(String node,long version,int workers,int queued,int backlog,Date seen,boolean online) {}
}
