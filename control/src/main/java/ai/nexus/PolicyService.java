package ai.nexus;

import java.util.*;
import java.util.concurrent.TimeUnit;
import java.time.Duration;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import java.security.Principal;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import static ai.nexus.AccessChecks.require;

/** 签发短期策略快照并按正式节点确认版本。 */
@Service
public class PolicyService {
    static final String ENV=System.getenv().getOrDefault("NEXUS_WORKSPACE","local");
    private final Store db;
    private final Timer snapshotQuery;
    private final Map<String,Timer> applied;
    PolicyService(Store db,MeterRegistry meters){
        this.db=db;
        snapshotQuery=meters.timer("nexus.snapshot.query");
        applied=Map.of("A",applicationTimer(meters,"A"),"B",applicationTimer(meters,"B"));
    }

    private static Timer applicationTimer(MeterRegistry meters,String node){
        return Timer.builder("nexus.policy.apply").tag("node",node)
                .serviceLevelObjectives(Duration.ofMillis(50),Duration.ofMillis(100),Duration.ofMillis(250),
                        Duration.ofMillis(500),Duration.ofSeconds(1),Duration.ofSeconds(2),Duration.ofSeconds(5))
                .register(meters);
    }

    /** 归属文件不可读时与网关一致，禁止在快照副本上发起评测。 */
    static boolean billingActive(){
        String role=System.getenv("NEXUS_WORKSPACE"), file=System.getenv("NEXUS_OWNER_FILE");
        if(role==null && file==null)return true;
        if(file==null || !("native".equals(role)||"docker".equals(role)))return false;
        try{return role.equals(java.nio.file.Files.readString(java.nio.file.Path.of(file)).strip());}
        catch(java.io.IOException e){return false;}
    }

    // 真实集群两台网关都确认策略后，才能向控制台报告已同步。
    Map<String,Object> visiblePolicy(){
        return "1".equals(System.getenv("NEXUS_LIVE"))?db.clusterPolicy():db.policy();
    }

    String snapshot(boolean rollouts,boolean compact,UUID authEpoch,UUID routeEpoch){
        // 一条语句拥有同一 MVCC 快照，避免跨多次往返持有连接。只复用匹配的分组，不能自行延长快照有效期。
        String snapshot=snapshotQuery.record(()->db.gatewaySnapshot(rollouts,compact,compact?Objects.toString(authEpoch,null):null,
                compact && rollouts?Objects.toString(routeEpoch,null):null));
        require(snapshot!=null,HttpStatus.SERVICE_UNAVAILABLE);
        return snapshot;
    }
    /** 兼容单网关。正式节点只统计每个新版本的首次确认，重复租约心跳不进入延迟分布。 */
    void ack(String node,long version){
        require(version>0 && (node==null||applied.containsKey(node)),HttpStatus.BAD_REQUEST);
        if(node==null){
            require(db.ack(version)==1,HttpStatus.CONFLICT);
            return;
        }
        Long micros=db.ackNode(node,version);
        require(micros!=null,HttpStatus.CONFLICT);
        if(micros>=0)applied.get(node).record(micros,TimeUnit.MICROSECONDS);
    }
}
