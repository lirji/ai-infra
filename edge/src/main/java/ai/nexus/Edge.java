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
        var users=new java.util.ArrayList<UserDetails>();
        // 附加只读账号按环境显式启用，未配置时不创建。
        for(String name:java.util.List.of("admin","team","viewer","finance")){
            String role=name.toUpperCase(java.util.Locale.ROOT);
            String password=System.getenv(role+"_PASSWORD");
            if(password==null)continue;
            if(password.length()<16)throw new IllegalStateException("本地凭证过短");
            users.add(User.withUsername(name).password("{noop}"+password).roles(role).build());
        }
        return new MapReactiveUserDetailsService(users);
    }
    @Bean SecurityWebFilterChain auth(ServerHttpSecurity h) {
        return h.csrf(c->c.disable()).authorizeExchange(a->a.pathMatchers("/actuator/**").permitAll()
          .anyExchange().authenticated()).httpBasic(withDefaults()).build();
    }
}
