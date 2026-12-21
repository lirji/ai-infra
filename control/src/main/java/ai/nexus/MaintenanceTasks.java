package ai.nexus;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Tag;
import java.util.List;
import java.util.concurrent.atomic.AtomicLong;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

/** 固定四类后台任务。每个任务单独提交和重排，沿用汇总、清理两条单线程队列。 */
@Component
final class MaintenanceTasks {
    private final Job usage,ledger,sessions,tickets;

    MaintenanceTasks(Store reports,SessionMapper identities,GovernanceMapper governance,
                     MeterRegistry metrics,TransactionTemplate transactions){
        usage=new Job(metrics,"usage",refresh(transactions,reports,reports::refreshDays));
        ledger=new Job(metrics,"ledger",refresh(transactions,reports,reports::refreshLedger));
        sessions=new Job(metrics,"sessions",()->identities.purge(SessionStore.WORKSPACE,64));
        tickets=new Job(metrics,"tickets",governance::clean);
    }

    /** 独立事务先设本地锁预算，再执行刷新。成功计数在提交后更新，事务结束自动恢复设置。 */
    private static Runnable refresh(TransactionTemplate transactions,Store reports,Runnable work){
        return ()->transactions.executeWithoutResult(status->{
            reports.limitRefresh();
            work.run();
        });
    }

    /** 重建按日统计。失败后请求仍能按原始明细计算。 */
    @Scheduled(fixedDelay=5000,scheduler="summaryScheduler")
    public void refreshUsage(){usage.run();}

    /** 账务与用量异步更新，互不依赖对方是否成功。 */
    @Scheduled(fixedDelay=5000,scheduler="summaryScheduler")
    public void refreshLedger(){ledger.run();}

    /** 无登录流量也回收本工作区过期身份和关联凭据。 */
    @Scheduled(fixedDelay=5000,scheduler="cleanupScheduler")
    public void purgeSessions(){sessions.run();}

    /** 过期网关票据不占用准入请求的执行时间。 */
    @Scheduled(fixedDelay=5000,scheduler="cleanupScheduler")
    public void purgeTickets(){tickets.run();}

    /** 名称仅来自固定调用点。Mapper 返回后事务已提交，失败保留上一次成功时刻。 */
    private static final class Job {
        private final Runnable work;
        private final AtomicLong last;
        private final Counter errors;
        Job(MeterRegistry metrics,String name,Runnable work){
            this.work=work;
            last=metrics.gauge("nexus.maintenance.last.success.seconds",List.of(Tag.of("task",name)),new AtomicLong());
            errors=metrics.counter("nexus.maintenance.errors","task",name);
        }
        void run(){
            try{
                work.run();
                last.set(System.currentTimeMillis()/1000);
            }catch(RuntimeException failure){
                errors.increment();
                throw failure;
            }
        }
    }
}
