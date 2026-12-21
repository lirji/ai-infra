package ai.nexus;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.autoconfigure.condition.ConditionalOnThreading;
import org.springframework.boot.autoconfigure.thread.Threading;
import org.springframework.boot.autoconfigure.web.embedded.TomcatVirtualThreadsWebServerFactoryCustomizer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/** 仅切换嵌入式 Tomcat 的请求线程。后台投递、清理与汇总继续使用各自的固定队列。 */
@Configuration(proxyBeanMethods=false)
@ConditionalOnThreading(Threading.PLATFORM)
@ConditionalOnProperty(name="nexus.http.virtual-threads",havingValue="true",matchIfMissing=true)
class HttpRequestThreads {
    private static final String PARALLELISM="jdk.virtualThreadScheduler.parallelism";
    private static final String LIMIT="jdk.virtualThreadScheduler.maxPoolSize";

    /** 连接上限限制进入 Tomcat 的请求。调度器由 JVM 共享，只在启动参数未指定时设置本机默认值。 */
    @Bean
    TomcatVirtualThreadsWebServerFactoryCustomizer requestThreads(){
        if(System.getProperty(PARALLELISM)==null && System.getProperty(LIMIT)==null){
            System.setProperty(PARALLELISM,"4");
            System.setProperty(LIMIT,"8");
        }
        return new TomcatVirtualThreadsWebServerFactoryCustomizer();
    }
}
