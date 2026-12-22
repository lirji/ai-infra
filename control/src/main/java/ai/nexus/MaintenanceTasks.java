package ai.nexus;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Tag;
import java.util.List;
import java.util.concurrent.atomic.AtomicLong;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

/** 固定后台任务。每个任务单独提交和重排，沿用汇总、清理两条单线程队列。 */
@Component
final class MaintenanceTasks {
    private final Job usage,ledger,sessions,tickets,backlog;

    /** 保持指标强引用，未完成首次采样前用负值明确表示未知。 */
    private static final class Progress {
        final AtomicLong days,age;
        final Counter completed;
        Progress(MeterRegistry metrics,String task){
            var tags=List.of(Tag.of("task",task));
            days=metrics.gauge("nexus.summary.pending.days",tags,new AtomicLong(-1));
            age=metrics.gauge("nexus.summary.oldest.seconds",tags,new AtomicLong(-1));
            completed=metrics.counter("nexus.summary.refreshed.days",tags);
        }
        void sample(List<Store.Backlog> rows,String task){
            var row=rows.stream().filter(r->task.equals(r.task())).findFirst().orElse(new Store.Backlog(task,0,0));
            days.set(row.days());
            age.set(row.seconds());
        }
    }

    MaintenanceTasks(Store reports,SessionMapper identities,GovernanceMapper governance,
                     MeterRegistry metrics,TransactionTemplate transactions){
        var daily=new Progress(metrics,"usage");
        var billing=new Progress(metrics,"ledger");
        usage=new Job(metrics,"usage",refresh(transactions,reports,reports::refreshDays,daily));
        ledger=new Job(metrics,"ledger",refresh(transactions,reports,reports::refreshLedger,billing));
        backlog=new Job(metrics,"backlog",()->{
            var rows=reports.backlog();
            daily.sample(rows,"usage");
            billing.sample(rows,"ledger");
        });
        sessions=new Job(metrics,"sessions",()->identities.purge(SessionStore.WORKSPACE,64));
        tickets=new Job(metrics,"tickets",governance::clean);
    }

    /** 独立事务先设本地锁预算，再执行刷新。成功计数在提交后更新，事务结束自动恢复设置。 */
    private static Runnable refresh(TransactionTemplate transactions,Store reports,
                                    java.util.function.LongSupplier work,Progress progress){
        return ()->{
            Long days=transactions.execute(status->{
                reports.limitRefresh();
                return work.getAsLong();
            });
            if(days!=null)progress.completed.increment(days);
        };
    }

    /** 在已有汇总线程串行采样。失败保留上次读数及采样时间，不影响刷新事务。 */
    @Scheduled(fixedDelay=15000,scheduler="summaryScheduler")
    public void sampleBacklog(){backlog.run();}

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
        private final io.micrometer.core.instrument.Timer lag;
        private final long period;
        private long due;
        Job(MeterRegistry metrics,String name,Runnable work){
            this.work=work;
            lag=metrics.timer("nexus.maintenance.delay","task",name);
            period=java.util.concurrent.TimeUnit.SECONDS.toNanos("backlog".equals(name)?15:5);
            last=metrics.gauge("nexus.maintenance.last.success.seconds",List.of(Tag.of("task",name)),new AtomicLong());
            errors=metrics.counter("nexus.maintenance.errors","task",name);
        }
        void run(){
            // 固定延迟从上次结束计时。测同队列等待和 JVM 调度迟到，排除任务自身执行耗时。
            if(due!=0)lag.record(Math.max(0,System.nanoTime()-due),java.util.concurrent.TimeUnit.NANOSECONDS);
            try{
                work.run();
                last.set(System.currentTimeMillis()/1000);
            }catch(RuntimeException failure){
                errors.increment();
                throw failure;
            }finally{
                due=System.nanoTime()+period;
            }
        }
    }
}
