package ai.nexus;
import org.springframework.boot.*;
import org.springframework.boot.autoconfigure.*;
import org.springframework.cloud.gateway.route.*;
import org.springframework.cloud.gateway.route.builder.*;
import org.springframework.context.annotation.*;
import org.springframework.security.authentication.*;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.http.client.reactive.ReactorClientHttpConnector;
import reactor.netty.http.client.HttpClient;
import reactor.netty.resources.ConnectionProvider;
import java.time.Duration;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseCookie;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import org.springframework.security.config.web.server.ServerHttpSecurity;
import org.springframework.security.web.server.SecurityWebFilterChain;


/** 管理入口仅代理管理接口，推理流与内部同步不经过这里。 */
@SpringBootApplication
public class Edge {
    // 隔离验收可以指定本机临时控制面端口，禁止指定外部地址。
    private final String control="http://127.0.0.1:"+Integer.parseInt(System.getenv().getOrDefault("NEXUS_CONTROL_PORT","19101"));
    public static void main(String[] args){
        // 账号由控制面统一管理，边缘进程无需持有任何管理密码。
        SpringApplication.run(Edge.class,args);
    }
    /** 原生滚动期间仅接受启动器配置的本地标记，不接受请求指定的地址。 */
    private static final String STANDBY="http://127.0.0.1:19141";
    private boolean rolling(){
        String file=System.getenv("NEXUS_ROLLING_FILE");
        return file!=null && java.nio.file.Files.isRegularFile(java.nio.file.Path.of(file));
    }
    private java.net.URI identity(){
        return java.net.URI.create((rolling()?STANDBY:control)+"/admin/v1/identity");
    }
    @Bean RouteLocator routes(RouteLocatorBuilder b) {
        return b.routes().route("standby",r->r.path("/admin/v1/**").and().predicate(e->rolling()).uri(STANDBY))
            .route("admin",r->r.path("/admin/v1/**").uri(control)).build();
    }
    /** 身份检查的空闲连接先于上游代理淘汰。固定总连接数，禁止底层隐式叠加重试。 */
    @Bean(destroyMethod="dispose")
    ConnectionProvider identityPool(@org.springframework.beans.factory.annotation.Value(
            "${nexus.identity.max-connections:32}") int connections){
        // 只接受受控档位。连接数不改变逐次鉴权和请求总期限。
        if(!java.util.Set.of(16,24,32,40).contains(connections))
            throw new IllegalArgumentException("身份连接数超出试验范围");
        return ConnectionProvider.builder("identity").maxConnections(connections).pendingAcquireMaxCount(IdentityProbe.CAPACITY)
            .pendingAcquireTimeout(Duration.ofSeconds(3)).metrics(true)
            // 优先复用刚完成的热连接，空闲连接在后台释放，避免低负载循环唤醒整个池。
            .lifo().maxIdleTime(Duration.ofSeconds(2)).evictInBackground(Duration.ofSeconds(1)).build();
    }
    /** Basic 和会话共用连接，不共享认证头或认证结果。 */
    @Bean WebClient identityClient(ConnectionProvider identityPool, io.micrometer.observation.ObservationRegistry registry){
        return WebClient.builder().baseUrl(control).observationRegistry(registry)
            .clientConnector(new ReactorClientHttpConnector(HttpClient.create(identityPool).disableRetry(true))).build();
    }
    /** 其他标签页可能已经注销中央身份。仅在明确退出且凭据被拒绝时过期本页 Cookie，保留 401 和所有鉴权检查。 */
    private static void expireRejectedLogout(ServerWebExchange exchange,String id){
        var request=exchange.getRequest();
        if(request.getMethod()!=HttpMethod.DELETE || !"/admin/v1/session".equals(request.getPath().value())
                || !"console".equals(request.getHeaders().getFirst("X-Nexus")) || !id.matches("[a-f0-9]{48}"))return;
        var name="nexus_sid_"+id;
        if(!request.getCookies().containsKey(name))return;
        var response=exchange.getResponse();
        response.beforeCommit(()->{
            if(HttpStatus.UNAUTHORIZED.equals(response.getStatusCode()))
                response.addCookie(ResponseCookie.from(name,"").path("/admin/v1").httpOnly(true)
                    .sameSite("Strict").secure("https".equals(request.getURI().getScheme())).maxAge(Duration.ZERO).build());
            return Mono.empty();
        });
    }

    /** 边缘层只校验身份，不缓存租户权限。转发后控制面独立鉴权并按目标资源校验。 */
    @Bean ReactiveAuthenticationManager accounts(WebClient identityClient,IdentityProbe probe){
        return auth->Mono.deferContextual(context->probe.verify(identityClient.get().uri(identity())
            .header("User-Agent",context.getOrDefault("nexus.agent",""))
            .headers(headers->headers.setBasicAuth(auth.getName(),auth.getCredentials().toString())),auth.getName()));
    }
    @Bean SecurityWebFilterChain auth(ServerHttpSecurity h,ReactiveAuthenticationManager accounts,
                                     WebClient identityClient,IdentityProbe probe) {
        // 企业令牌和会话逐次交给控制面验证，内部身份接口只接收当前标签对应的 Cookie。
        var bearer=new org.springframework.security.web.server.authentication.AuthenticationWebFilter(
            (ReactiveAuthenticationManager) auth->probe.verify(identityClient.get().uri(identity())
            .header("Authorization",auth.getCredentials().toString())
            .header("User-Agent",auth.getDetails() instanceof String agent?agent:"")
            .cookies(c->{if(auth.getDetails() instanceof org.springframework.http.HttpCookie cookie)
                c.add(cookie.getName(),cookie.getValue());}),"enterprise"));
        // Bearer 失败不得触发浏览器的本地 Basic 账号弹窗。
        bearer.setAuthenticationFailureHandler((exchange,failure)->{
            var response=exchange.getExchange().getResponse();
            if(failure instanceof AuthenticationServiceException){
                response.setStatusCode(org.springframework.http.HttpStatus.SERVICE_UNAVAILABLE);
                return response.setComplete();
            }
            response.setStatusCode(org.springframework.http.HttpStatus.UNAUTHORIZED);
            response.getHeaders().set("WWW-Authenticate","Bearer");
            return response.setComplete();
        });
        bearer.setServerAuthenticationConverter(exchange->reactor.core.publisher.Mono.justOrEmpty(
            exchange.getRequest().getHeaders().getFirst("Authorization")).filter(v->v.startsWith("Bearer ")||v.startsWith("Nexus "))
            .map(v->{
                var token=UsernamePasswordAuthenticationToken.unauthenticated("console",v);
                if(v.startsWith("Nexus ")){
                    String id=v.substring(6);
                    token.setDetails(exchange.getRequest().getCookies().getFirst("nexus_sid_"+id));
                    expireRejectedLogout(exchange,id);
                }
                if(v.startsWith("Bearer "))token.setDetails(exchange.getRequest().getHeaders().getFirst("User-Agent"));
                return token;
            }));
        // HTTP_BASIC 在 AUTHENTICATION 之前。两类过滤器都要收到相同的浏览器信息与限流响应。
        // 内部身份请求不接收客户端声明的 IP。
        h.addFilterBefore((exchange,chain)->chain.filter(exchange)
            .onErrorResume(IdentityProbe.Limited.class,limited->{
                var response=exchange.getResponse();
                response.setStatusCode(HttpStatus.TOO_MANY_REQUESTS);
                response.getHeaders().set(org.springframework.http.HttpHeaders.RETRY_AFTER,limited.seconds);
                return response.setComplete();
            }).contextWrite(context->
            context.put("nexus.agent",java.util.Objects.toString(exchange.getRequest().getHeaders().getFirst("User-Agent"),""))),
            org.springframework.security.config.web.server.SecurityWebFiltersOrder.HTTP_BASIC);
        h.addFilterAt(bearer,org.springframework.security.config.web.server.SecurityWebFiltersOrder.AUTHENTICATION);
        return h.csrf(c->c.disable()).securityContextRepository(org.springframework.security.web.server.context.NoOpServerSecurityContextRepository.getInstance())
          .authorizeExchange(a->a.pathMatchers("/actuator/**","/admin/v1/sso").permitAll()
          .anyExchange().authenticated()).httpBasic(c->c.authenticationManager(accounts)).build();
    }
}
