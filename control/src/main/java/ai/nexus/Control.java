package ai.nexus;
import org.springframework.boot.*;
import org.springframework.boot.autoconfigure.*;
import org.springframework.context.annotation.*;
import org.springframework.security.core.userdetails.*;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.web.SecurityFilterChain;
import static org.springframework.security.config.Customizer.withDefaults;

/** 管理接口使用独立身份，内部路由另验服务令牌。 */
@SpringBootApplication
public class Control {
    public static void main(String[] args){ for(String key:new String[]{"ADMIN_PASSWORD","TEAM_PASSWORD"}) {
            if(System.getenv(key)==null||System.getenv(key).length()<16) throw new IllegalStateException("本地凭证未配置");
        }
        SpringApplication.run(Control.class,args); }
    @Bean
    public org.springframework.security.core.userdetails.UserDetailsService users() {
        return new org.springframework.security.provisioning.InMemoryUserDetailsManager(
            User.withUsername("admin").password("{noop}"+System.getenv("ADMIN_PASSWORD")).roles("ADMIN").build(),
            User.withUsername("team").password("{noop}"+System.getenv("TEAM_PASSWORD")).roles("TEAM").build());
    }
    @Bean SecurityFilterChain auth(HttpSecurity h) throws Exception {
        return h.csrf(c->c.disable()).sessionManagement(s->s.sessionCreationPolicy(
          org.springframework.security.config.http.SessionCreationPolicy.STATELESS))
          .authorizeHttpRequests(a->a.dispatcherTypeMatchers(jakarta.servlet.DispatcherType.ERROR).permitAll().requestMatchers("/internal/**","/actuator/**").permitAll()
          .anyRequest().authenticated()).httpBasic(withDefaults()).build();
    }
}
