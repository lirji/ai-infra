package ai.nexus;

import java.util.*;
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
    private final io.micrometer.core.instrument.Timer snapshotQuery;
    PolicyService(Store db,io.micrometer.core.instrument.MeterRegistry meters){
        this.db=db;
        snapshotQuery=meters.timer("nexus.snapshot.query");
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
    void ack(String node,long version){
        require(version>0 && (node==null||Set.of("A","B").contains(node)),HttpStatus.BAD_REQUEST);
        require((node==null?db.ack(version):db.ackNode(node,version))==1,HttpStatus.CONFLICT);
    }
}
