package ai.nexus;

import io.micrometer.core.instrument.MeterRegistry;
import java.util.concurrent.TimeUnit;
import org.apache.ibatis.executor.Executor;
import org.apache.ibatis.mapping.MappedStatement;
import org.apache.ibatis.plugin.*;
import org.apache.ibatis.session.ResultHandler;
import org.apache.ibatis.session.RowBounds;
import org.springframework.stereotype.Component;

/** 按固定 Mapper 语句标识统计慢调用，含取连接、数据库等待和映射。禁止采集参数或 SQL 正文。 */
@Component
@Intercepts({
    @Signature(type=Executor.class,method="query",args={MappedStatement.class,Object.class,RowBounds.class,ResultHandler.class}),
    @Signature(type=Executor.class,method="update",args={MappedStatement.class,Object.class})
})
public final class MapperTiming implements Interceptor {
    private final MeterRegistry meters;
    public MapperTiming(MeterRegistry meters){this.meters=meters;}

    /** 保留异常原貌，慢失败和慢成功都计入耗时。 */
    @Override public Object intercept(Invocation call) throws Throwable {
        long start=System.nanoTime();
        try{return call.proceed();}
        finally{
            long elapsed=System.nanoTime()-start;
            if(elapsed>=TimeUnit.MILLISECONDS.toNanos(250)){
                String statement=((MappedStatement)call.getArgs()[0]).getId();
                meters.timer("nexus.mapper.slow","statement",statement).record(elapsed,TimeUnit.NANOSECONDS);
            }
        }
    }
}
