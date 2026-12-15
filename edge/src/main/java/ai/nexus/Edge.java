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
    public static void main(String[] args){
        // 账号由控制面统一管理，边缘进程无需持有任何管理密码。
        SpringApplication.run(Edge.class,args);
    }
    @Bean RouteLocator routes(RouteLocatorBuilder b) {
        return b.routes().route("admin",r->r.path("/admin/v1/**").uri("http://127.0.0.1:19101")).build();
    }
    /** 边缘层只校验身份，不缓存租户权限。转发后控制面独立鉴权并按目标资源校验。 */
    @Bean ReactiveAuthenticationManager accounts(){
        var client=WebClient.create("http://127.0.0.1:19101");
        return auth->client.get().uri("/admin/v1/identity")
            .headers(headers->headers.setBasicAuth(auth.getName(),auth.getCredentials().toString()))
            .retrieve().toBodilessEntity().timeout(java.time.Duration.ofSeconds(4))
            .<org.springframework.security.core.Authentication>map(ok->UsernamePasswordAuthenticationToken.authenticated(auth.getName(),null,java.util.List.of()))
            .onErrorMap(e->new BadCredentialsException("身份校验失败"));
    }
    @Bean SecurityWebFilterChain auth(ServerHttpSecurity h,ReactiveAuthenticationManager accounts) {
        return h.csrf(c->c.disable()).securityContextRepository(org.springframework.security.web.server.context.NoOpServerSecurityContextRepository.getInstance())
          .authorizeExchange(a->a.pathMatchers("/actuator/**").permitAll()
          .anyExchange().authenticated()).httpBasic(c->c.authenticationManager(accounts)).build();
    }
}
