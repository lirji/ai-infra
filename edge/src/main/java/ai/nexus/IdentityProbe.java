package ai.nexus;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.security.authentication.BadCredentialsException;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.stereotype.Component;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.reactive.function.client.WebClientRequestException;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.netty.http.client.PrematureCloseException;

/** 三类凭据共用等待上限、错误分类和重试策略。发往控制面的每一次请求仍独立核验。 */
@Component
final class IdentityProbe {
    static final int CAPACITY=544;
    private final Semaphore slots;
    private final Counter saturated,upstream,unavailable,queueTimeouts;
    private final Timer verification;

    IdentityProbe(@Value("${nexus.identity.capacity:544}") int capacity,MeterRegistry meters){
        if(capacity<1 || capacity>CAPACITY)throw new IllegalArgumentException("身份校验容量超出范围");
        slots=new Semaphore(capacity);
        meters.gauge("nexus.identity.available",slots,Semaphore::availablePermits);
        verification=meters.timer("nexus.identity.verification");
        saturated=meters.counter("nexus.identity.rejected","reason","capacity");
        queueTimeouts=meters.counter("nexus.identity.queue.timeouts");
        upstream=meters.counter("nexus.identity.rejected","reason","upstream");
        unavailable=meters.counter("nexus.identity.rejected","reason","unavailable");
    }

    /** 入口不阻塞事件线程。仅响应到达前的身份 GET 可以重试一次，原业务请求不在重试范围内。 */
    Mono<Authentication> verify(WebClient.RequestHeadersSpec<?> request,String principal){
        // 核验完成后下游可能同步发起下一次核验。先归还名额再通知下游，取消时也只清理一次。
        return Mono.using(()->{
            if(!slots.tryAcquire())throw limit(saturated,null);
            return System.nanoTime();
        },start->{
            Mono<Authentication> attempt=Mono.defer(()->request.<Authentication>exchangeToMono(response->{
                    var status=response.statusCode();
                    if(status.is2xxSuccessful())
                        return Mono.just(UsernamePasswordAuthenticationToken.authenticated(principal,null,List.of()));
                    if(status.value()==401)return Mono.error(new BadCredentialsException("身份校验失败"));
                    if(status.value()==429)
                        return Mono.error(limit(upstream,response.headers().asHttpHeaders().getFirst(HttpHeaders.RETRY_AFTER)));
                    return Mono.error(offline());
                }));
            // 仅首次响应前断连时重新订阅原始 GET。第二次失败直接分类，两次共用超时和名额。
            return attempt.onErrorResume(e->e instanceof WebClientRequestException &&
                        e.getCause() instanceof PrematureCloseException,e->attempt)
                    .timeout(Duration.ofSeconds(4))
                    .onErrorMap(this::classify);
        },start->{
            long elapsed=System.nanoTime()-start;
            slots.release();
            verification.record(elapsed,TimeUnit.NANOSECONDS);
        },true);
    }

    /** 连接池的获取超时归入入口排队。建立连接、等待上游和总预算失败仍返回依赖不可用。 */
    private Throwable classify(Throwable error){
        if(error instanceof WebClientRequestException && error.getCause() instanceof TimeoutException){
            // 沿用原准入拒绝总量，同时能单独核对已入队的连接等待超时。
            queueTimeouts.increment();
            return limit(saturated,null);
        }
        if(error instanceof Limited || error instanceof ResponseStatusException || error instanceof BadCredentialsException)return error;
        return offline();
    }

    private ResponseStatusException offline(){
        unavailable.increment();
        return new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE,"身份服务暂时不可用");
    }

    /** 交给认证前置过滤器完成响应，避免通用错误页丢弃退避时间。 */
    static final class Limited extends RuntimeException {
        final String seconds;
        private Limited(String seconds){
            super("身份请求过多",null,false,false);
            this.seconds=seconds;
        }
    }

    /** 只允许控制面契约内的十进制秒数。未知值采用短暂退避，不透传任意上游响应头。 */
    private static Limited limit(Counter counter,String delay){
        counter.increment();
        String seconds=delay!=null && delay.matches("[1-9][0-9]{0,4}")?delay:"1";
        return new Limited(seconds);
    }
}
