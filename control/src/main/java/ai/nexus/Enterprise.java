package ai.nexus;

import java.net.URI;
import java.util.*;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.oauth2.jwt.*;
import org.springframework.security.oauth2.server.resource.InvalidBearerTokenException;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.stereotype.Component;

/** 只信任部署方设置的签发方与资源受众，外部声明不能直接授予本地角色。 */
@Component
public class Enterprise {
    final AuthPlatform platform;
    final SessionVault vault;

    final io.micrometer.observation.ObservationRegistry observations;

    Enterprise(io.micrometer.core.instrument.MeterRegistry meters,io.micrometer.observation.ObservationRegistry observations){
        this.observations=observations;
        platform=AuthPlatform.enabled()?new AuthPlatform(setting("CLIENT"),setting("AUDIENCE"),meters,observations):null;
        vault=platform!=null && System.getenv("NEXUS_AUTH_SESSION_KEYS")!=null
            ?new SessionVault(System.getenv("NEXUS_AUTH_SESSION_KEYS")):null;
    }

    private static final Map<String,String> ADMINS=administrators();

    /** 仅本机允许固定多个主体，每个中央主体和成员都只能绑定一次。 */
    private static Map<String,String> administrators(){
        var binding=System.getenv("NEXUS_AUTH_LOCAL_ADMIN");
        if(binding==null)return Map.of();
        var admins=new HashMap<String,String>();
        var principals=new HashSet<String>();
        var members=new HashSet<String>();
        for(String item:binding.split(",",-1)){
            var parts=item.split(":",-1);
            if(!AuthPlatform.local() || parts.length!=4 || !"1".equals(parts[3]))
                throw new IllegalStateException("本机管理员绑定无效");
            for(int i=0;i<3;i++)
                if(!UUID.fromString(parts[i]).toString().equals(parts[i]))
                    throw new IllegalStateException("管理员标识格式无效");
            if(!principals.add(parts[1]) || !members.add(parts[2]) ||
                    admins.put(parts[0],item.substring(parts[0].length()+1))!=null)
                throw new IllegalStateException("管理员重复绑定");
        }
        return Map.copyOf(admins);
    }

    /** 审计使用独立的主体标识，保留 admin 专供本地密码入口。 */
    static String resolve(String subject,String member,String mapped){
        if(reserved(subject))return mapped==null && ADMINS.get(subject).equals(member) ? "@"+subject : null;
        return mapped!=null && (mapped.startsWith("@") || "admin".equals(mapped))?null:mapped;
    }

    static boolean reserved(String subject){return subject!=null && ADMINS.containsKey(subject);}

    /** 仅接受服务器验证过的主体，用户名或前缀本身不授予权限。 */
    public static boolean isPlatform(String login){
        return "admin".equals(login) || (login!=null && login.startsWith("@") && reserved(login.substring(1)));
    }

    static List<SimpleGrantedAuthority> authorities(String login){
        return List.of(new SimpleGrantedAuthority(isPlatform(login)?"ROLE_ADMIN":"ROLE_MEMBER"));
    }

    static String issuer(){return System.getenv("NEXUS_OIDC_ISSUER");}
    static boolean enabled(){return issuer()!=null&&!issuer().isBlank();}
    private static String setting(String key){
        var value=System.getenv("NEXUS_OIDC_"+key);
        if(value==null||value.isBlank())throw new IllegalStateException("缺少企业登录配置 "+key);
        return value;
    }

    /** 只公开浏览器所需的公共客户端配置，不接收客户端密钥。 */
    public Map<String,Object> config(){
        if(!enabled())return Map.of("enabled",false);
        var data = new LinkedHashMap<String,Object>(Map.of("enabled",true,"issuer",issuer(),"client",setting("CLIENT"),"scope",System.getenv().getOrDefault("NEXUS_OIDC_SCOPE","openid")));
        if(AuthPlatform.local())data.put("primary","casdoor");
        return data;
    }

    void install(HttpSecurity h,TenantMapper tenants) throws Exception {
        boolean central=AuthPlatform.enabled();
        if(!enabled()&&!central)return;
        if(!enabled())throw new IllegalStateException("中央认证必须配置企业签发方");
        URI uri=URI.create(issuer());
        if(!central && (uri.getHost()==null||uri.getUserInfo()!=null||uri.getQuery()!=null||uri.getFragment()!=null||
           !("https".equals(uri.getScheme())||("http".equals(uri.getScheme())&&"127.0.0.1".equals(uri.getHost())))))
            throw new IllegalStateException("企业签发方必须使用 HTTPS 或本机回环");
        String audience=setting("AUDIENCE"),client=setting("CLIENT"),group=System.getenv("NEXUS_OIDC_GROUP");
        if(!central && client.equals(audience))throw new IllegalStateException("资源受众必须与客户端标识分离");
        // 日常入口延迟加载固定 JWKS，身份服务故障时仍可独立启动并使用应急账号。
        if(AuthPlatform.local() && vault==null)throw new IllegalStateException("日常登录必须开启中央成员复核");
        var decoder=AuthPlatform.local()
                ? NimbusJwtDecoder.withJwkSetUri(issuer()+"/.well-known/jwks").build()
                : NimbusJwtDecoder.withIssuerLocation(issuer()).build();
        decoder.setJwtValidator(JwtValidators.createDefaultWithIssuer(issuer()));
        if(central)h.oauth2ResourceServer(o->o.authenticationEntryPoint((req,res,error)->{
            if(error instanceof org.springframework.security.oauth2.core.OAuth2AuthenticationException failure
                    && AuthPlatform.UNAVAILABLE.equals(failure.getError().getErrorCode()))res.setStatus(503);
            else new org.springframework.security.oauth2.server.resource.web.BearerTokenAuthenticationEntryPoint()
                    .commence(req,res,error);
        }));
        h.oauth2ResourceServer(o->o.jwt(j->j.decoder(decoder).jwtAuthenticationConverter(jwt->{
            var groups=jwt.getClaim("groups");
            String party=jwt.getClaimAsString("azp");
            if(party==null)party=jwt.getClaimAsString("client_id");
            if(jwt.getExpiresAt()==null||!jwt.getExpiresAt().isAfter(java.time.Instant.now())||jwt.getSubject()==null||
               jwt.getAudience()==null||!jwt.getAudience().contains(audience)||!client.equals(party)||
               (group!=null&&!(groups instanceof Collection<?> c&&c.contains(group))))
                throw new InvalidBearerTokenException("企业令牌范围无效");
            String member=platform==null?null:platform.verify(jwt);
            String login=resolve(jwt.getSubject(),member,tenants.resolve(issuer(),jwt.getSubject()));
            if(login==null)throw new InvalidBearerTokenException("未绑定企业身份");
            var auth=new JwtAuthenticationToken(jwt,authorities(login),login);
            if(member!=null)auth.setDetails(member);
            return auth;
        })));
    }
}
