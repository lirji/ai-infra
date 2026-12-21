package ai.nexus;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;

/** 每实例三个固定延迟队列，每队列最多占一条数据库连接。慢汇总不能挤占投递和回收。 */
@Configuration(proxyBeanMethods=false)
class TaskSchedules {
    private ThreadPoolTaskScheduler scheduler(String name){
        var pool=new ThreadPoolTaskScheduler();
        pool.setPoolSize(1);
        pool.setThreadNamePrefix("nexus-"+name+"-");
        pool.setRemoveOnCancelPolicy(true);
        pool.setContinueExistingPeriodicTasksAfterShutdownPolicy(false);
        pool.setExecuteExistingDelayedTasksAfterShutdownPolicy(false);
        pool.setAwaitTerminationSeconds(6);
        return pool;
    }

    @Bean ThreadPoolTaskScheduler relayScheduler(){return scheduler("relay");}
    @Bean ThreadPoolTaskScheduler cleanupScheduler(){return scheduler("cleanup");}
    @Bean ThreadPoolTaskScheduler summaryScheduler(){return scheduler("summary");}
}
