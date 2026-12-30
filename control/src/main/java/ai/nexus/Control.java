package ai.nexus;
import org.springframework.boot.*;
import org.springframework.boot.autoconfigure.*;
import org.springframework.context.annotation.*;
import org.springframework.security.core.userdetails.*;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.servlet.util.matcher.PathPatternRequestMatcher;
import static org.springframework.http.HttpMethod.GET;
import static org.springframework.security.config.Customizer.withDefaults;

/** 管理接口使用独立身份，内部路由另验服务令牌。 */
@org.springframework.scheduling.annotation.EnableScheduling
@SpringBootApplication
public class Control {
    private static final java.util.regex.Pattern LOGIN=java.util.regex.Pattern.compile("[a-z][a-z0-9_.-]{2,39}");
    public static void main(String[] args){ for(String key:new String[]{"ADMIN_PASSWORD","TEAM_PASSWORD"}) {
            if(System.getenv(key)==null||System.getenv(key).length()<16) throw new IllegalStateException("本地凭证未配置");
        }
        SpringApplication.run(Control.class,args); }
    @Bean
    public org.springframework.security.core.userdetails.UserDetailsService users(TenantMapper tenants) {
        var users=new java.util.ArrayList<UserDetails>();
        // 附加只读账号按环境显式启用，未配置时不创建。
        for(String name:java.util.List.of("admin","team","viewer","finance")){
            String role=name.toUpperCase(java.util.Locale.ROOT);
            String password=System.getenv(role+"_PASSWORD");
            if(password==null)continue;
            if(password.length()<16)throw new IllegalStateException("本地凭证过短");
            users.add(User.withUsername(name).password("{noop}"+password).roles(role).build());
        }
        var builtin=new org.springframework.security.provisioning.InMemoryUserDetailsManager(users);
        return name->{
            if(!LOGIN.matcher(name).matches())throw new UsernameNotFoundException("账号不存在");
            // Basic 登录与存量密码会话共用此校验，禁止从旧登录页或直接调用接口绕行。
            if(AuthPlatform.local() && !"admin".equals(name))throw new UsernameNotFoundException("请使用统一身份登录");
            if(builtin.userExists(name))return builtin.loadUserByUsername(name);
            String digest=tenants.digest(name);
            if(digest==null)throw new UsernameNotFoundException("账号不存在");
            return User.withUsername(name).password("{bcrypt}"+digest).roles("MEMBER").build();
        };
    }
    @Bean SecurityFilterChain auth(HttpSecurity h,TenantMapper tenants,ConsoleSessions sessions,Enterprise enterprise,AccountMapper accounts,
            org.springframework.transaction.support.TransactionTemplate transactions) throws Exception {
        enterprise.install(h,tenants);
        h.addFilterBefore(new LoginGuard(accounts,transactions),
                org.springframework.security.oauth2.server.resource.web.authentication.BearerTokenAuthenticationFilter.class);
        h.addFilterBefore(sessions.filter(),org.springframework.security.web.authentication.AnonymousAuthenticationFilter.class);
        // 本服务只有根路径的 MVC Servlet。直接使用相同的路径语法，避免每条安全规则重复查找控制器。
        var paths=PathPatternRequestMatcher.withDefaults();
        return h.csrf(c->c.disable()).sessionManagement(s->s.sessionCreationPolicy(
          org.springframework.security.config.http.SessionCreationPolicy.STATELESS))
          .authorizeHttpRequests(a->a.dispatcherTypeMatchers(jakarta.servlet.DispatcherType.ERROR).permitAll()
          .requestMatchers(paths.matcher("/internal/**"),paths.matcher("/actuator/**"),paths.matcher("/admin/v1/sso")).permitAll()
          .requestMatchers(paths.matcher(ConsoleSessions.PATH),paths.matcher("/admin/v1/account"),
              paths.matcher("/admin/v1/account/**"),paths.matcher("/admin/v1/identity"),
              paths.matcher("/admin/v1/tenancy"),paths.matcher("/admin/v1/tenancy/**")).authenticated()
          .requestMatchers(paths.matcher(GET,"/admin/v1/projects/*/ledger"),paths.matcher(GET,"/admin/v1/projects/*/ops/billing"),
              paths.matcher(GET,"/admin/v1/projects/*/ops/billing/task-costs/value"),
              paths.matcher(GET,"/admin/v1/projects/*/ops/billing/lines")).hasAnyRole("ADMIN","FINANCE","MEMBER")
          .requestMatchers(paths.matcher(GET,"/admin/v1/projects/*/overview"),
              paths.matcher(GET,"/admin/v1/projects/*/ops/task-diagnostics"),
              paths.matcher(GET,"/admin/v1/projects/*/ops/live")).hasAnyRole("ADMIN","TEAM","VIEWER","MEMBER")
          .anyRequest().hasAnyRole("ADMIN","TEAM","MEMBER")).httpBasic(withDefaults()).build();
    }
}
