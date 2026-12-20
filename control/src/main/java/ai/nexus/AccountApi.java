package ai.nexus;

import java.security.Principal;
import java.util.*;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.*;
import static org.springframework.http.HttpStatus.*;

/** 个人中心只接受已配对的浏览器会话，不接受客户端指定账号。 */
@RestController
@RequestMapping("/admin/v1/account")
public class AccountApi {
    static final String WORKSPACE=System.getenv().getOrDefault("NEXUS_WORKSPACE","local");
    private final AccountMapper accounts;

    public AccountApi(AccountMapper accounts){this.accounts=accounts;}

    record Client(String ip,String device,String browser){}
    /** 只保存粗粒度环境。接入端不使用可伪造的转发地址来做账号保护。 */
    static Client client(HttpServletRequest req){
        String agent=Objects.toString(req.getHeader("User-Agent"),"");
        String browser=agent.contains("Edg/")?"Edge":agent.contains("Firefox/")?"Firefox":
            agent.contains("Chrome/")?"Chrome":agent.contains("Safari/")?"Safari":"其他";
        String device=agent.contains("Android")?"Android":agent.contains("iPhone")||agent.contains("iPad")?"iOS":
            agent.contains("Windows")?"Windows":agent.contains("Macintosh")?"macOS":agent.contains("Linux")?"Linux":"其他";
        return new Client(req.getRemoteAddr(),device,browser);
    }

    private byte[] current(HttpServletRequest req){
        Object fp=req.getAttribute(ConsoleSessions.PATH);
        AccessChecks.require(fp instanceof byte[],FORBIDDEN);
        return (byte[])fp;
    }

    /** 设备列表必须仍包含当前会话，已下线请求不能再读取个人数据。 */
    @GetMapping
    @Transactional(readOnly=true)
    public Object account(Principal user,HttpServletRequest req,@RequestParam(defaultValue="all") String view){
        String login=user.getName();
        // 老客户端仍取完整响应。分视图读取与完整读取使用同一会话和工作区限制。
        AccessChecks.require(Set.of("all","summary","devices","history").contains(view),BAD_REQUEST);
        if(!view.equals("all")){
            var row=accounts.summary(WORKSPACE,login,current(req));
            AccessChecks.require(row!=null,UNAUTHORIZED);
            var profile=row.get("nickname")==null?Map.of():Map.of("nickname",row.get("nickname"),"avatar",row.get("avatar"));
            row.remove("active");
            row.remove("nickname");
            row.remove("avatar");
            var result=new HashMap<String,Object>();
            result.put("profile",profile);
            if(row.get("event")!=null)result.put("alert",row);
            if(view.equals("devices")){
                var devices=accounts.devices(WORKSPACE,login,current(req));
                AccessChecks.require(devices.stream().anyMatch(d->Boolean.TRUE.equals(d.get("current_session"))),UNAUTHORIZED);
                result.put("devices",devices);
            }
            if(view.equals("history"))result.put("events",accounts.events(WORKSPACE,login));
            return result;
        }
        var devices=accounts.devices(WORKSPACE,login,current(req));
        AccessChecks.require(devices.stream().anyMatch(d->Boolean.TRUE.equals(d.get("current_session"))),UNAUTHORIZED);
        return Map.of("profile",Objects.requireNonNullElse(accounts.profile(WORKSPACE,login),Map.of()),
                "devices",devices,"events",accounts.events(WORKSPACE,login));
    }

    /** 跨账号日志仅限平台管理员。 */
    @GetMapping("/events")
    public Object events(Principal user,HttpServletRequest req){
        current(req);
        AccessChecks.require(Enterprise.isPlatform(user.getName()),FORBIDDEN);
        return accounts.events(WORKSPACE,null);
    }

    public record Profile(String nickname,String avatar){}
    /** 不允许外部头像 URL，避免在管理页面引入跟踪资源。 */
    @PostMapping(value="/profile",headers="X-Nexus=console")
    @ResponseStatus(NO_CONTENT)
    public void profile(Principal user,HttpServletRequest req,@RequestBody Profile profile){
        current(req);
        AccessChecks.require(profile.nickname!=null && !profile.nickname.isBlank() && profile.nickname.length()<=40 &&
            profile.nickname.chars().noneMatch(Character::isISOControl) && profile.avatar!=null &&
            Set.of("blue","green","purple","orange").contains(profile.avatar),BAD_REQUEST);
        accounts.save(WORKSPACE,user.getName(),profile.nickname.strip(),profile.avatar);
    }

    public record Termination(UUID id,boolean others){}
    /** 指定单个会话或明确选择全部其他设备，拒绝空目标和冲突输入。 */
    @PostMapping(value="/terminate",headers="X-Nexus=console")
    @Transactional
    public Object terminate(Principal user,HttpServletRequest req,@RequestBody Termination target){
        AccessChecks.require((target.id==null)==target.others,BAD_REQUEST);
        int count=accounts.end(WORKSPACE,current(req),Objects.toString(target.id,null),user.getName(),user.getName(),"TERMINATE");
        AccessChecks.require(target.others || count==1,CONFLICT);
        return Map.of("count",count);
    }
}
