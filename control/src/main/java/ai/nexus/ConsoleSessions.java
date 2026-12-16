package ai.nexus;

import jakarta.servlet.*;
import jakarta.servlet.http.*;
import java.io.IOException;
import java.security.*;
import java.time.*;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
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
    private final SecureRandom random=new SecureRandom();
    private final Map<String,Session> sessions=new ConcurrentHashMap<>();
    private final TenantMapper tenants;
    private final UserDetailsService users;
    private record Session(String login, Instant expires, byte[] proof, String subject,
                           byte[] version, List<GrantedAuthority> roles) {}

    public ConsoleSessions(TenantMapper tenants,UserDetailsService users){
        this.tenants=tenants;
        this.users=users;
    }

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
        Map<String,Object> identity=null;
        if(bootstrap){
            var scopes=tenants.scopes(auth.getName());
            if(scopes.stream().noneMatch(s->Boolean.TRUE.equals(s.get("enabled"))))
                throw new ResponseStatusException(HttpStatus.FORBIDDEN);
            identity=TenantApi.identityWithProjects(auth,scopes);
        }
        Instant now=Instant.now(),expires=now.plus(TTL);
        String subject=null;
        byte[] version=null;
        if(auth instanceof JwtAuthenticationToken jwt){
            subject=jwt.getToken().getSubject();
            if(jwt.getToken().getExpiresAt().isBefore(expires))expires=jwt.getToken().getExpiresAt();
        }else{
            version=hash(users.loadUserByUsername(auth.getName()).getPassword());
        }
        String id=nonce(),secret=nonce();
        var session=new Session(auth.getName(),expires,hash(secret),subject,version,List.copyOf(auth.getAuthorities()));
        synchronized(sessions){
            sessions.values().removeIf(s->!s.expires().isAfter(now));
            if(sessions.size()>=1024)throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS);
            sessions.put(id,session);
        }
        cookie(req,res,id,secret,Duration.between(now,expires));
        return bootstrap?Map.of("id",id,"identity",identity):Map.of("id",id);
    }

    /** 先撤销服务端记录，再通知浏览器删除凭据。 */
    @DeleteMapping(value=PATH,headers="X-Nexus=console")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void logout(HttpServletRequest req,HttpServletResponse res){
        if(req.getAttribute(PATH) instanceof String id){
            sessions.remove(id);
            cookie(req,res,id,"",Duration.ZERO);
        }
    }

    /** 密码变更、账号删除和企业解绑立即失效。项目权限仍由原接口逐次读取。 */
    private boolean valid(Session session){
        if(!session.expires().isAfter(Instant.now()))return false;
        if(session.subject()!=null)
            return session.login().equals(tenants.resolve(Enterprise.issuer(),session.subject()));
        try{
            return MessageDigest.isEqual(session.version(),hash(users.loadUserByUsername(session.login()).getPassword()));
        }catch(UsernameNotFoundException missing){return false;}
    }

    OncePerRequestFilter filter(){
        return new OncePerRequestFilter(){
            @Override protected void doFilterInternal(HttpServletRequest req,HttpServletResponse res,
                    FilterChain chain) throws IOException,ServletException {
                String header=req.getHeader(HttpHeaders.AUTHORIZATION);
                if(header!=null&&header.startsWith("Nexus ")){
                    String id=header.substring(6);
                    Session session=sessions.get(id);
                    Cookie[] cookies=req.getCookies();
                    if(session==null||cookies==null||Arrays.stream(cookies).noneMatch(c->
                          c.getName().equals(PREFIX+id)&&MessageDigest.isEqual(session.proof(),hash(c.getValue())))){
                        res.setStatus(401);
                        return;
                    }
                    if(!valid(session)){
                        sessions.remove(id,session);
                        res.setStatus(401);
                        return;
                    }
                    req.setAttribute(PATH,id);
                    SecurityContextHolder.getContext().setAuthentication(
                        UsernamePasswordAuthenticationToken.authenticated(session.login(),null,session.roles()));
                }
                chain.doFilter(req,res);
            }
        };
    }
}
