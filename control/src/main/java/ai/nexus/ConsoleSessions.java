package ai.nexus;

import jakarta.servlet.*;
import jakarta.servlet.http.*;
import java.io.IOException;
import java.security.*;
import java.time.*;
import java.util.*;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.dao.DataAccessException;
import org.springframework.transaction.TransactionException;
import org.springframework.http.*;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.*;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.core.userdetails.*;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.filter.OncePerRequestFilter;
import org.springframework.web.server.ResponseStatusException;
import static java.nio.charset.StandardCharsets.UTF_8;

/** 控制台会话需要同时提供标签页标识与 HttpOnly 随机凭据，任何一项单独泄漏均不可登录。 */
@RestController
public class ConsoleSessions {
    static final String PATH="/admin/v1/session";
    private static final Duration TTL=Duration.ofHours(8);
    private static final String PREFIX="nexus_sid_";
    private static final java.util.regex.Pattern NONCE=java.util.regex.Pattern.compile("[a-f0-9]{48}");
    private final SecureRandom random=new SecureRandom();
    private final SessionStore sessions;
    private final Enterprise enterprise;
    private final MonitorShadow shadow;
    private final AuthorizationService authorization;
    private final TenantMapper tenants;
    private final UserDetailsService users;

    public ConsoleSessions(TenantMapper tenants,UserDetailsService users,SessionStore sessions,Enterprise enterprise,MonitorShadow shadow,
                           AuthorizationService authorization){
        this.authorization=authorization;
        this.shadow=shadow;
        this.enterprise=enterprise;
        this.sessions=sessions;
        this.tenants=tenants;
        this.users=users;
    }

    /** 浏览器只取得公开的联合登录配置。 */
    @GetMapping("/admin/v1/sso")
    public Map<String,Object> config(){return enterprise.config();}

    private static byte[] hash(String value){
        try{return MessageDigest.getInstance("SHA-256").digest(value.getBytes(UTF_8));}
        catch(NoSuchAlgorithmException e){throw new IllegalStateException(e);}
    }
    private String nonce(){
        byte[] bytes=new byte[24];
        random.nextBytes(bytes);
        return HexFormat.of().formatHex(bytes);
    }
    private void cookie(HttpServletRequest req,HttpServletResponse res,String id,String secret,Duration age){
        res.addHeader(HttpHeaders.SET_COOKIE,ResponseCookie.from(PREFIX+id,secret)
            .path("/admin/v1").httpOnly(true).sameSite("Strict").secure(req.isSecure()).maxAge(age).build().toString());
        res.setHeader(HttpHeaders.CACHE_CONTROL,"no-store");
    }

    /** 只接受初始密码认证或经验证的企业身份，禁止使用旧会话续签。 */
    @PostMapping(value=PATH,headers="X-Nexus=console")
    public Map<String,Object> issue(Authentication auth,HttpServletRequest req,HttpServletResponse res,
            @RequestParam(defaultValue="false") boolean bootstrap){
        if(req.getAttribute(PATH)!=null)throw new ResponseStatusException(HttpStatus.FORBIDDEN);
        // 先验证存在可用项目，再分配会话。旧客户端仍只接收 id。
        var identity=bootstrap?authorization.identity(auth,AuthorizationService.ProjectView.BOOTSTRAP):null;
        Instant now=Instant.now(),expires=now.plus(TTL);
        String subject=null;
        if(auth instanceof JwtAuthenticationToken jwt){
            subject=jwt.getToken().getSubject();
            // 试点保留短会话上限，启用复核也不能延长令牌有效期。
            if(AuthPlatform.enabled() && !AuthPlatform.local())expires=now.plus(Duration.ofMinutes(5));
            if(jwt.getToken().getExpiresAt().isBefore(expires))expires=jwt.getToken().getExpiresAt();
        }
        // 以秒为精度，防止数据库时间精度转换导致绑定校验失败。
        expires=Instant.ofEpochSecond(expires.getEpochSecond());
        if(!expires.isAfter(now))throw new ResponseStatusException(HttpStatus.UNAUTHORIZED);
        String id=nonce(),secret=nonce(),login=auth.getName();
        String version=subject==null?users.loadUserByUsername(login).getPassword():enterpriseVersion();
        var entry=new SessionMapper.Entry(login,subject,binding(secret,login,subject,expires,version),expires,false,null,null,null);
        byte[] fingerprint=hash(id+secret);
        SessionVault.Sealed proof=null;
        if(enterprise.vault!=null && auth instanceof JwtAuthenticationToken jwt){
            if(!(jwt.getDetails() instanceof String member))throw new ResponseStatusException(HttpStatus.UNAUTHORIZED);
            proof=enterprise.vault.seal(fingerprint,entry.binding(),member,jwt.getToken().getTokenValue());
        }
        if(!sessions.create(fingerprint,entry,SessionClient.from(req),proof))throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS);
        cookie(req,res,id,secret,Duration.between(now,expires));
        return bootstrap?Map.of("id",id,"identity",identity,"expiresAt",expires):Map.of("id",id);
    }

    /** 先撤销服务端记录，再通知浏览器删除凭据。 */
    @DeleteMapping(value=PATH,headers="X-Nexus=console")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void logout(HttpServletRequest req,HttpServletResponse res){
        if(req.getAttribute(PATH) instanceof byte[] fingerprint){
            sessions.revoke(fingerprint,"LOGOUT");
            cookie(req,res,req.getHeader(HttpHeaders.AUTHORIZATION).substring(6),"",Duration.ZERO);
        }
    }

    /** 企业身份配置变化后必须重新登录，避免跨签发方复用同名主体。 */
    private String enterpriseVersion(){
        String pilot=AuthPlatform.enabled()?System.getenv("NEXUS_OIDC_MODE")+"|"+System.getenv("NEXUS_AUTH_TENANT")+"|"
                +System.getenv("NEXUS_AUTH_ORG")+"|":"";
        return (enterprise.vault==null?"":"recheck|")+pilot+Arrays.stream(new String[]{"ISSUER","CLIENT","AUDIENCE","GROUP","SCOPE"})
                .map(key->System.getenv("NEXUS_OIDC_"+key)).map(value->value==null?"-":value.length()+":"+value)
                .collect(java.util.stream.Collectors.joining());
    }

    /** 使用仅浏览器持有的随机值做密钥，持久化记录不含密码摘要或可直接重放的凭据。 */
    private static byte[] binding(String secret,String login,String subject,Instant expires,String version){
        try{
            var mac=Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret.getBytes(UTF_8),"HmacSHA256"));
            for(String value:new String[]{System.getenv("NEXUS_WORKSPACE"),login,subject,expires.toString(),version}){
                String part=value==null?"-":value.length()+":"+value;
                mac.update(part.getBytes(UTF_8));
            }
            return mac.doFinal();
        }catch(GeneralSecurityException e){throw new IllegalStateException(e);}
    }

    /** 角色来自当前账号，企业主体每次核对绑定。拒绝改密、删除、解绑和超期会话。 */
    private Collection<? extends GrantedAuthority> roles(SessionMapper.Entry entry,String secret){
        if(!entry.expires().isAfter(Instant.now()))return null;
        String version;
        Collection<? extends GrantedAuthority> authorities;
        if(entry.subject()!=null){
            if(!Enterprise.enabled())return null;
            version=enterpriseVersion();
            authorities=Enterprise.authorities(entry.login());
        }else{
            try{
                UserDetails user=users.loadUserByUsername(entry.login());
                version=user.getPassword();
                authorities=user.getAuthorities();
            }catch(UsernameNotFoundException missing){return null;}
        }
        return MessageDigest.isEqual(entry.binding(),binding(secret,entry.login(),entry.subject(),entry.expires(),version))
            ?authorities:null;
    }

    /** 存储暂不可用时不误判为会话过期，也不携带旧身份放行。 */
    @ExceptionHandler({DataAccessException.class,TransactionException.class,SessionVault.Unavailable.class})
    @ResponseStatus(HttpStatus.SERVICE_UNAVAILABLE)
    public void unavailable(){}

    private boolean authenticate(HttpServletRequest req,String id){
        if(!NONCE.matcher(id).matches()||req.getCookies()==null)return false;
        for(Cookie cookie:req.getCookies()){
            if(!cookie.getName().equals(PREFIX+id)||!NONCE.matcher(cookie.getValue()).matches())continue;
            byte[] fingerprint=hash(id+cookie.getValue());
            var entry=sessions.find(fingerprint);
            if(entry==null)return false;
            var authorities=roles(entry,cookie.getValue());
            if(authorities==null){
                sessions.revoke(fingerprint,"INVALID");
                return false;
            }
            var auth=UsernamePasswordAuthenticationToken.authenticated(entry.login(),null,authorities);
            // 不在数据库事务内访问治理服务。签名失效、成员代际变化和依赖异常都不得回落本地权限。
            String member=null;
            if(entry.subject()!=null && enterprise.vault!=null){
                var proof=entry.proof();
                if(proof==null)return false;
                var parts=enterprise.vault.open(fingerprint,entry.binding(),proof);
                if(parts==null || parts.length!=2)return false;
                try{
                    if(!parts[0].equals(enterprise.platform.resolve(parts[1]))){
                        sessions.revoke(fingerprint,"INVALID");
                        return false;
                    }
                }catch(org.springframework.security.oauth2.server.resource.InvalidBearerTokenException rejected){
                    // 已明确停用或注销的会话不能在账号重新启用后恢复。服务故障仍保留重试机会。
                    sessions.revoke(fingerprint,"INVALID");
                    return false;
                }
                member=parts[0];
                shadow.attach(auth,parts[1],member);
            }
            if(entry.subject()!=null){
                var mapped=tenants.resolve(Enterprise.issuer(),entry.subject());
                if(!entry.login().equals(Enterprise.resolve(entry.subject(),member,mapped))){
                    sessions.revoke(fingerprint,"INVALID");
                    return false;
                }
            }
            // 仍逐请求查库鉴权，只在数据库判定间隔已到时执行带条件的在线时间更新。
            if(entry.seenDue() && !"/admin/v1/identity".equals(req.getRequestURI()))sessions.touch(fingerprint);
            req.setAttribute(PATH+".expires",entry.expires().toString());
            req.setAttribute(PATH,fingerprint);
            SecurityContextHolder.getContext().setAuthentication(auth);
            return true;
        }
        return false;
    }

    OncePerRequestFilter filter(){
        return new OncePerRequestFilter(){
            @Override protected void doFilterInternal(HttpServletRequest req,HttpServletResponse res,
                    FilterChain chain) throws IOException,ServletException {
                String header=req.getHeader(HttpHeaders.AUTHORIZATION);
                if(header!=null&&header.startsWith("Nexus ")){
                    try{
                        if(!authenticate(req,header.substring(6))){res.setStatus(401);return;}
                        res.setHeader("X-Nexus-Expires",(String)req.getAttribute(PATH+".expires"));
                    }catch(org.springframework.security.oauth2.core.OAuth2AuthenticationException failure){
                        res.setStatus(AuthPlatform.UNAVAILABLE.equals(failure.getError().getErrorCode())?503:401);
                        return;
                    }catch(DataAccessException|TransactionException|SessionVault.Unavailable failure){
                        res.setStatus(503);
                        return;
                    }
                }
                chain.doFilter(req,res);
            }
        };
    }
}
