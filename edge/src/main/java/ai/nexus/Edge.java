package ai.nexus;
import org.springframework.boot.*;
import org.springframework.boot.autoconfigure.*;
import org.springframework.cloud.gateway.route.*;
import org.springframework.cloud.gateway.route.builder.*;
import org.springframework.context.annotation.*;
import org.springframework.security.authentication.*;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.reactive.function.client.WebClientRequestException;
import org.springframework.http.client.reactive.ReactorClientHttpConnector;
import reactor.netty.http.client.HttpClient;
import reactor.netty.http.client.PrematureCloseException;
import reactor.netty.resources.ConnectionProvider;
import reactor.util.retry.Retry;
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
    ConnectionProvider identityPool(){
        return ConnectionProvider.builder("identity").maxConnections(32).pendingAcquireMaxCount(64)
            .maxIdleTime(Duration.ofSeconds(2)).build();
    }
    /** Basic 和会话共用连接，不共享认证头或认证结果。 */
    @Bean WebClient identityClient(ConnectionProvider identityPool){
        return WebClient.builder().baseUrl(control)
            .clientConnector(new ReactorClientHttpConnector(HttpClient.create(identityPool).disableRetry(true))).build();
    }
    /** 只重试未收到响应的身份 GET，超时预算覆盖两次尝试，拒绝和业务写入不参与。 */
    private static Retry identityRetry(){
        return Retry.max(1).filter(e->e instanceof WebClientRequestException &&
            e.getCause() instanceof PrematureCloseException);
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
    @Bean ReactiveAuthenticationManager accounts(WebClient identityClient){
        return auth->Mono.deferContextual(context->identityClient.get().uri(identity())
            .header("User-Agent",context.getOrDefault("nexus.agent",""))
            .headers(headers->headers.setBasicAuth(auth.getName(),auth.getCredentials().toString()))
            .retrieve().toBodilessEntity().retryWhen(identityRetry()).timeout(Duration.ofSeconds(4))
            .<org.springframework.security.core.Authentication>map(ok->UsernamePasswordAuthenticationToken.authenticated(auth.getName(),null,java.util.List.of())))
            // 仅控制面明确拒绝身份时提示密码错误。连接失败、超时和服务故障保留可重试语义。
            .onErrorMap(e->e instanceof org.springframework.web.reactive.function.client.WebClientResponseException.Unauthorized
                ?new BadCredentialsException("身份校验失败")
                :e instanceof org.springframework.web.reactive.function.client.WebClientResponseException.TooManyRequests
                ?new org.springframework.web.server.ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS)
                :new org.springframework.web.server.ResponseStatusException(
                    org.springframework.http.HttpStatus.SERVICE_UNAVAILABLE,"身份服务暂时不可用"));
    }
    @Bean SecurityWebFilterChain auth(ServerHttpSecurity h,ReactiveAuthenticationManager accounts,WebClient identityClient) {
        // 企业令牌逐次交给控制面验证，业务请求继续转发原始令牌。
        // 刷新会话时只向内部身份接口转发与当前标签对应的 Cookie。
        var bearer=new org.springframework.security.web.server.authentication.AuthenticationWebFilter(
            (ReactiveAuthenticationManager) auth->identityClient.get().uri(identity())
            .header("Authorization",auth.getCredentials().toString())
            .header("User-Agent",auth.getDetails() instanceof String agent?agent:"")
            .cookies(c->{if(auth.getDetails() instanceof org.springframework.http.HttpCookie cookie)
                c.add(cookie.getName(),cookie.getValue());}).retrieve().toBodilessEntity().retryWhen(identityRetry()).timeout(Duration.ofSeconds(4))
            .<org.springframework.security.core.Authentication>map(ok->UsernamePasswordAuthenticationToken.authenticated("enterprise",null,java.util.List.of()))
            .onErrorMap(e->e instanceof org.springframework.web.reactive.function.client.WebClientResponseException.Unauthorized
                ?new BadCredentialsException("身份校验失败")
                :new AuthenticationServiceException("身份服务暂时不可用")));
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
        // 内部身份请求仅透传浏览器类别判定所需的请求头，不转发客户端声明的 IP。
        h.addFilterBefore((exchange,chain)->chain.filter(exchange).contextWrite(context->
            context.put("nexus.agent",java.util.Objects.toString(exchange.getRequest().getHeaders().getFirst("User-Agent"),""))),
            org.springframework.security.config.web.server.SecurityWebFiltersOrder.AUTHENTICATION);
        h.addFilterAt(bearer,org.springframework.security.config.web.server.SecurityWebFiltersOrder.AUTHENTICATION);
        return h.csrf(c->c.disable()).securityContextRepository(org.springframework.security.web.server.context.NoOpServerSecurityContextRepository.getInstance())
          .authorizeExchange(a->a.pathMatchers("/actuator/**","/admin/v1/sso").permitAll()
          .anyExchange().authenticated()).httpBasic(c->c.authenticationManager(accounts)).build();
    }
}
