package ai.nexus;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import java.util.concurrent.atomic.AtomicLong;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/** 运营事件在本地数据库可靠交接。采集端只读上次采样，不占用业务连接。 */
@Component
public class EventRelay {
    private final GovernanceMapper db;
    private final Counter moved;
    private final Counter errors;
    private final AtomicLong oldest;
    private final AtomicLong last;

    public EventRelay(GovernanceMapper db,MeterRegistry metrics){
        this.db=db;
        moved=metrics.counter("nexus.relay.delivered");
        errors=metrics.counter("nexus.relay.errors");
        oldest=metrics.gauge("nexus.relay.oldest.seconds",new AtomicLong());
        last=metrics.gauge("nexus.relay.last.success.seconds",new AtomicLong());
    }

    /** 投递与出队单语句提交。其他控制面跳过已锁行，失败后下一轮继续。 */
    @Scheduled(fixedDelay=1000,scheduler="relayScheduler")
    public void deliver(){
        try{
            moved.increment(db.deliver());
            oldest.set(db.oldest());
            last.set(System.currentTimeMillis()/1000);
        }catch(RuntimeException failure){
            errors.increment();
            throw failure;
        }
    }

    /** 从准入请求迁出过期清理。没有新流量也可以回收旧记录。 */
    @Scheduled(fixedDelay=5000,scheduler="cleanupScheduler")
    public void expire(){db.clean();}
}
