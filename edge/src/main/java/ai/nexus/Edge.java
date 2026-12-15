package ai.nexus;
import org.springframework.boot.*;
import org.springframework.boot.autoconfigure.*;
import org.springframework.cloud.gateway.route.*;
import org.springframework.cloud.gateway.route.builder.*;
import org.springframework.context.annotation.*;
import org.springframework.security.core.userdetails.*;
import org.springframework.security.config.web.server.ServerHttpSecurity;
import org.springframework.security.web.server.SecurityWebFilterChain;
import static org.springframework.security.config.Customizer.withDefaults;

/** 管理入口仅代理管理接口，推理流与内部同步不经过这里。 */
@SpringBootApplication
public class Edge {
    public static void main(String[] args){ for(String key:new String[]{"ADMIN_PASSWORD","TEAM_PASSWORD"}) {
            if(System.getenv(key)==null||System.getenv(key).length()<16) throw new IllegalStateException("本地凭证未配置");
        }
        SpringApplication.run(Edge.class,args); }
    @Bean RouteLocator routes(RouteLocatorBuilder b) {
        return b.routes().route("admin",r->r.path("/admin/v1/**").uri("http://127.0.0.1:19101")).build();
    }
    @Bean
    public ReactiveUserDetailsService users() {
        return new MapReactiveUserDetailsService(
            User.withUsername("admin").password("{noop}"+System.getenv("ADMIN_PASSWORD")).roles("ADMIN").build(),
            User.withUsername("team").password("{noop}"+System.getenv("TEAM_PASSWORD")).roles("TEAM").build());
    }
    @Bean SecurityWebFilterChain auth(ServerHttpSecurity h) {
        return h.csrf(c->c.disable()).authorizeExchange(a->a.pathMatchers("/actuator/**").permitAll()
          .anyExchange().authenticated()).httpBasic(withDefaults()).build();
    }
}
