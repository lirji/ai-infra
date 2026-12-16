package ai.nexus;

import java.time.Instant;
import java.util.Map;
import java.util.concurrent.locks.ReentrantLock;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

/** 仅合并管理员全局汇总。先在接口独立验权，等待刷新时不持有数据库连接。 */
@Service
public class TrendSnapshot {
    private final TransactionTemplate read;
    private final GovernanceMapper db;
    private final ReentrantLock lock=new ReentrantLock();
    private record Snapshot(long started,Map<String,Object> result) {}
    private final Map<Integer,Snapshot> windows=new java.util.concurrent.ConcurrentHashMap<>();

    public TrendSnapshot(PlatformTransactionManager manager,GovernanceMapper db){
        this.db=db;
        read=new TransactionTemplate(manager);
        read.setIsolationLevel(TransactionDefinition.ISOLATION_REPEATABLE_READ);
        read.setReadOnly(true);
        read.setTimeout(4);
    }
    private boolean fresh(Snapshot s){return s!=null && System.nanoTime()-s.started()<15_000_000_000L;}

    /** 每实例至多一个历史查询事务。失败不延长旧快照，避免慢查询挤占心跳池。 */
    public Map<String,Object> load(int minutes){
        var cached=windows.get(minutes);
        if(fresh(cached))return cached.result();
        try{
            if(!lock.tryLock(350,java.util.concurrent.TimeUnit.MILLISECONDS))
                throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE);
        }catch(InterruptedException e){
            Thread.currentThread().interrupt();
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE);
        }
        try{
            if(!fresh(windows.get(minutes))){
                long start=System.nanoTime();
                Map<String,Object> data=read.execute(tx->Map.of("sampled",Instant.now(),"traffic",db.traffic(minutes),
                    "previous",db.previousCalls(minutes),"discounts",db.discounts(),
                    "expenses",db.expenses(),"efficiency",db.efficiency()));
                windows.put(minutes,new Snapshot(start,data));
            }
            return windows.get(minutes).result();
        }finally{lock.unlock();}
    }
}
