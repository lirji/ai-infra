package ai.nexus;

import java.util.*;
import java.security.Principal;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import static ai.nexus.AccessChecks.require;

/** 项目授权与监控核验，内置角色使用稳定协议码，未知角色默认拒绝。 */
@Service
public class AuthorizationService {
    private final TenantMapper tenants;
    private final MonitorShadow shadow;
    AuthorizationService(TenantMapper tenants,MonitorShadow shadow){
        this.tenants=tenants;
        this.shadow=shadow;
    }

    private enum Role {
        PLATFORM("PLATFORM","TENANT","MEMBERS","BILLING","MONITOR","WORKSPACE","KEYS","RELEASE","SYSTEM"),
        OWNER("OWNER","MEMBERS","BILLING","MONITOR","WORKSPACE","KEYS","RELEASE"),
        MAINTAINER("MAINTAINER","WORKSPACE","MONITOR","KEYS","RELEASE"),
        OPERATOR("OPERATOR","MONITOR","WORKSPACE","KEYS"),
        VIEWER("VIEWER","MONITOR"),
        FINANCE("FINANCE","BILLING");
        final String code;
        final Set<String> permissions;
        Role(String code,String... actions){
            this.code=code;
            this.permissions=Set.of(actions);
        }
    }

    /** 自定义角色仅能组合明确允许委派的项目动作。 */
    static Set<String> permissions(Map<String,Object> scope){
        var role=(String)scope.get("role");
        boolean enabled=!Boolean.FALSE.equals(scope.get("enabled"));
        if(enabled && role!=null && role.startsWith("C_") && scope.get("actions") instanceof String actions)
            return Set.copyOf(Arrays.asList(actions.split(",")));
        if(!enabled)return "PLATFORM".equals(role)?Set.of("TENANT"):Set.of();
        if(role==null)return Set.of();
        for(Role item:Role.values())if(item.code.equals(role))return item.permissions;
        return Set.of();
    }

    void access(Principal user,int p){permit(user,p,"WORKSPACE",false);}
    /** 项目反查租户。涉及密钥和发布时锁定租户，避免与撤权交错。 */
    String permit(Principal user,int p,String action,boolean lock){
        // 先等并发撤权事务结束，再使用新语句的快照读取成员权限。
        if(lock)require(tenants.lockScope(p)!=null,HttpStatus.FORBIDDEN);
        var scope=tenants.role(user.getName(),p);
        require(scope!=null,HttpStatus.FORBIDDEN);
        var grants=AuthorizationService.permissions(scope);
        // 保留原有整组授权，细分动作只允许对应的写接口。
        require(grants.contains(action) || action.startsWith("KEY_") && grants.contains("KEYS")
                || action.startsWith("MODEL_") && grants.contains("RELEASE"),HttpStatus.FORBIDDEN);
        return (String)scope.get("role");
    }
    /** 记录两种判定的差异，响应始终按当前本地项目授权处理。 */
    void monitor(Principal user,int project,String route){
        var scope=tenants.role(user.getName(),project);
        boolean allowed=scope!=null && AuthorizationService.permissions(scope).contains("MONITOR");
        shadow.detail(user,project,scope,allowed,route);
        require(allowed,HttpStatus.FORBIDDEN);
    }
}
