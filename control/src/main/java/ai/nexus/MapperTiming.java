package ai.nexus;

import io.micrometer.core.instrument.MeterRegistry;
import java.util.concurrent.TimeUnit;
import io.micrometer.observation.Observation;
import io.micrometer.observation.ObservationRegistry;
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
    private final ObservationRegistry registry;

    /** 复用服务端请求的观测上下文，后台无父请求时只保留既有慢调用统计。 */
    public MapperTiming(MeterRegistry meters,ObservationRegistry registry){
        this.meters=meters;
        this.registry=registry;
    }

    /** 保留异常原貌，慢失败和慢成功都计入耗时。 */
    @Override public Object intercept(Invocation call) throws Throwable {
        long start=System.nanoTime();
        String statement=((MappedStatement)call.getArgs()[0]).getId();
        Observation observation=registry.getCurrentObservation()==null ? Observation.NOOP :
                Observation.createNotStarted("nexus.mapper",registry)
                        .lowCardinalityKeyValue("statement",statement).start();
        boolean success=false;
        try(var scope=observation.openScope()){
            Object result=call.proceed();
            success=true;
            return result;
        }
        finally{
            long elapsed=System.nanoTime()-start;
            // 数据库异常正文可能带 SQL 和参数，遥测只记录固定结果枚举。
            observation.lowCardinalityKeyValue("outcome",success?"success":"failure").stop();
            if(elapsed>=TimeUnit.MILLISECONDS.toNanos(250)){
                meters.timer("nexus.mapper.slow","statement",statement).record(elapsed,TimeUnit.NANOSECONDS);
            }
        }
    }
}
