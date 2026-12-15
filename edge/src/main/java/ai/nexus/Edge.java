package ai.nexus;
import org.springframework.boot.*;
import org.springframework.boot.autoconfigure.*;
import org.springframework.cloud.gateway.route.*;
import org.springframework.cloud.gateway.route.builder.*;
import org.springframework.context.annotation.*;
import org.springframework.security.authentication.*;
import org.springframework.web.reactive.function.client.WebClient;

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
    @Bean RouteLocator routes(RouteLocatorBuilder b) {
        return b.routes().route("admin",r->r.path("/admin/v1/**").uri(control)).build();
    }
    /** 边缘层只校验身份，不缓存租户权限。转发后控制面独立鉴权并按目标资源校验。 */
    @Bean ReactiveAuthenticationManager accounts(){
        var client=WebClient.create(control);
        return auth->client.get().uri("/admin/v1/identity")
            .headers(headers->headers.setBasicAuth(auth.getName(),auth.getCredentials().toString()))
            .retrieve().toBodilessEntity().timeout(java.time.Duration.ofSeconds(4))
            .<org.springframework.security.core.Authentication>map(ok->UsernamePasswordAuthenticationToken.authenticated(auth.getName(),null,java.util.List.of()))
            .onErrorMap(e->new BadCredentialsException("身份校验失败"));
    }
    @Bean SecurityWebFilterChain auth(ServerHttpSecurity h,ReactiveAuthenticationManager accounts) {
        // 企业令牌逐次交给控制面验证，业务请求继续转发原始令牌。
        var bearer=new org.springframework.security.web.server.authentication.AuthenticationWebFilter(
            (ReactiveAuthenticationManager) auth->WebClient.create(control).get().uri("/admin/v1/identity")
            .header("Authorization",auth.getCredentials().toString()).retrieve().toBodilessEntity().timeout(java.time.Duration.ofSeconds(4))
            .<org.springframework.security.core.Authentication>map(ok->UsernamePasswordAuthenticationToken.authenticated("enterprise",null,java.util.List.of()))
            .onErrorMap(e->new BadCredentialsException("企业身份校验失败")));
        // Bearer 失败不得触发浏览器的本地 Basic 账号弹窗。
        bearer.setAuthenticationFailureHandler((exchange,failure)->{
            var response=exchange.getExchange().getResponse();
            response.setStatusCode(org.springframework.http.HttpStatus.UNAUTHORIZED);
            response.getHeaders().set("WWW-Authenticate","Bearer");
            return response.setComplete();
        });
        bearer.setServerAuthenticationConverter(exchange->reactor.core.publisher.Mono.justOrEmpty(
            exchange.getRequest().getHeaders().getFirst("Authorization")).filter(v->v.startsWith("Bearer "))
            .map(v->UsernamePasswordAuthenticationToken.unauthenticated("enterprise",v)));
        h.addFilterAt(bearer,org.springframework.security.config.web.server.SecurityWebFiltersOrder.AUTHENTICATION);
        return h.csrf(c->c.disable()).securityContextRepository(org.springframework.security.web.server.context.NoOpServerSecurityContextRepository.getInstance())
          .authorizeExchange(a->a.pathMatchers("/actuator/**","/admin/v1/sso").permitAll()
          .anyExchange().authenticated()).httpBasic(c->c.authenticationManager(accounts)).build();
    }
}
