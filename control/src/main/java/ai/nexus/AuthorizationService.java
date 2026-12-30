package ai.nexus;

import java.util.*;
import java.security.Principal;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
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

    /** 仅在所列入口展示当前调用人的最终权限，不允许替其他账号请求中央授权。 */
    enum ProjectView {
        BOOTSTRAP("bootstrap"), TENANCY("tenancy"), WORKSPACE("workspace");
        final String route;
        ProjectView(String route){this.route=route;}
    }

    /** 初次登录和刷新共用同一套授权。拒绝创建没有可见项目的会话。 */
    Map<String,Object> identity(Principal user,ProjectView view){
        var projects=effectiveProjects(user,tenants.scopes(user.getName()),view);
        if(view==ProjectView.BOOTSTRAP)
            require(projects.stream().anyMatch(s->Boolean.TRUE.equals(s.get("enabled"))),HttpStatus.FORBIDDEN);
        return Map.of("login",user.getName(),"platform",Enterprise.isPlatform(user.getName()),"projects",projects);
    }

    /** 调用方先完成本地快照并归还连接。中央权限只可缩小本地已授权范围。 */
    List<Map<String,Object>> effectiveProjects(Principal user,List<Map<String,Object>> scopes,ProjectView view){
        var visible=shadow.list(user,scopes,view.route);
        var result=new ArrayList<Map<String,Object>>(visible.size());
        for(var scope:visible){
            var copy=new LinkedHashMap<>(scope);
            copy.computeIfAbsent("permissions",ignored->permissions(scope).stream().sorted().toList());
            result.add(copy);
        }
        return result;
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

    /** 明确每项写权限可由哪个旧版整组权限覆盖，新增动作默认不继承。 */
    enum Action {
        WORKSPACE("WORKSPACE"), BILLING("BILLING"), RELEASE("RELEASE"),
        KEY_ISSUE("KEY_ISSUE","KEYS"), KEY_ROTATE("KEY_ROTATE","KEYS"), KEY_REVOKE("KEY_REVOKE","KEYS"),
        MODEL_CREATE("MODEL_CREATE","RELEASE"), MODEL_PUBLISH("MODEL_PUBLISH","RELEASE");
        private final String code,group;
        Action(String code){this(code,null);}
        Action(String code,String group){this.code=code;this.group=group;}
        boolean allowed(Set<String> grants){return grants.contains(code) || group!=null && grants.contains(group);}
    }

    void access(Principal user,int p){permit(user,p,Action.WORKSPACE,false);}
    /** 项目反查租户。涉及密钥和发布时锁定租户，避免与撤权交错。 */
    String permit(Principal user,int p,Action action,boolean lock){
        // 先等并发撤权事务结束，再使用新语句的快照读取成员权限。
        if(lock)require(tenants.lockScope(p)!=null,HttpStatus.FORBIDDEN);
        var scope=tenants.role(user.getName(),p);
        require(scope!=null,HttpStatus.FORBIDDEN);
        var grants=AuthorizationService.permissions(scope);
        require(action.allowed(grants),HttpStatus.FORBIDDEN);
        return (String)scope.get("role");
    }
    /** 发布时在租户锁内重查审批人当前权限，不接受调用方自报的角色。 */
    boolean mayReviewRelease(String login,int p){
        var scope=tenants.role(login,p);
        return scope!=null && Action.RELEASE.allowed(permissions(scope));
    }
    /** 对照时记录差异，强制模式由中央和本地同时允许。 */
    void monitor(Principal user,int project,String route){
        var scope=tenants.role(user.getName(),project);
        boolean allowed=scope!=null && AuthorizationService.permissions(scope).contains("MONITOR");
        shadow.detail(user,project,scope,allowed,route);
        require(allowed,HttpStatus.FORBIDDEN);
    }
}
