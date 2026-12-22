package ai.nexus;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import java.time.Duration;
import org.springframework.http.HttpStatus;
import org.springframework.security.authentication.BadCredentialsException;
import org.springframework.web.reactive.function.client.ClientResponse;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

/** 单名额下在同一个回调里立即验证下一笔，避免依靠网络与线程调度概率复现误限流。 */
public final class IdentityProbeTest {
    private static WebClient.RequestHeadersSpec<?> request(HttpStatus status) {
        return WebClient.builder().exchangeFunction(req -> status == null
                ? Mono.never() : Mono.just(ClientResponse.create(status).build()))
                .build().get().uri("http://127.0.0.1/identity");
    }

    /** 上游错误和成功都必须先释放名额。长请求取消只能释放一次。 */
    public static void main(String[] args) {
        var meters = new SimpleMeterRegistry();
        try {
            var probe = new IdentityProbe(1, meters);
            var available = meters.get("nexus.identity.available").gauge();
            var timer = meters.get("nexus.identity.verification").timer();
            var user = probe.verify(request(HttpStatus.SERVICE_UNAVAILABLE), "a")
                    .onErrorResume(ResponseStatusException.class, ex -> {
                        assert ex.getStatusCode().value() == 503;
                        return probe.verify(request(HttpStatus.UNAUTHORIZED), "b");
                    })
                    .onErrorResume(BadCredentialsException.class, ex -> probe.verify(request(HttpStatus.OK), "c"))
                    .flatMap(ok -> probe.verify(request(HttpStatus.OK), "d"))
                    .block(Duration.ofSeconds(2));
            assert user != null && user.getName().equals("d");
            assert available.value() == 1 && timer.count() == 4;

            var held = probe.verify(request(null), "e").subscribe();
            assert available.value() == 0;
            try {
                probe.verify(request(HttpStatus.OK), "f").block(Duration.ofSeconds(2));
                throw new AssertionError("占满时未拒绝");
            } catch (IdentityProbe.Limited expected) {
                assert timer.count() == 4 && available.value() == 0;
            } finally {
                held.dispose();
                held.dispose();
            }
            assert available.value() == 1 && timer.count() == 5;
        } finally { meters.close(); }
    }
}
