package ai.nexus;

import java.security.*;
import java.util.*;
import java.math.BigDecimal;
import java.time.Instant;
import org.springframework.web.bind.annotation.*;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import static org.springframework.http.HttpStatus.*;

/** 由控制面解析当前身份，租户、项目与授权有效期均取自数据库。 */
@RestController
@RequestMapping("/admin/v1")
public class TenantApi {
    private final TenantMapper tenants;
    private final Store store;
    private final MonitorShadow shadow;
    private final SecureRandom random=new SecureRandom();
    public TenantApi(TenantMapper tenants,Store store,MonitorShadow shadow){this.shadow=shadow;this.tenants=tenants;this.store=store;}

    /** 边缘认证只读取身份，不接受代理传入的角色。 */
    @GetMapping("/identity")
    public Map<String,String> identity(Principal user){return Map.of("login",user.getName());}

    /** 动作代码供控制台判断入口，写请求仍会单独授权。 */
    @GetMapping("/tenancy")
    public Map<String,Object> tenancy(Principal user){
        var scopes=tenants.scopes(user.getName());
        scopes=shadow.list(user,scopes,"tenancy");
        return identityWithProjects(user,scopes);
    }

    /** 初次登录与刷新共用项目和权限映射，避免两条路径产生差异。 */
    static Map<String,Object> identityWithProjects(Principal user,List<Map<String,Object>> scopes){
        // 不同 JVM 的不可变集合迭代顺序可能不同，统一对外数组顺序，授权仍按集合判断。
        for(var s:scopes)s.putIfAbsent("permissions",permissions(s).stream().sorted().toList());
        return Map.of("login",user.getName(),"platform",Enterprise.isPlatform(user.getName()),"projects",scopes);
    }

    /** 自定义角色仅能组合明确允许委派的项目动作。 */
    static Set<String> permissions(Map<String,Object> scope){
        var role=(String)scope.get("role");
        boolean enabled=!Boolean.FALSE.equals(scope.get("enabled"));
        if(enabled && role!=null && role.startsWith("C_") && scope.get("actions") instanceof String actions)
            return Set.copyOf(Arrays.asList(actions.split(",")));
        if(!enabled)return "PLATFORM".equals(role)?Set.of("TENANT"):Set.of();
        if(role==null)return Set.of();
        return switch(role){
            case "PLATFORM" -> Set.of("TENANT","MEMBERS","BILLING","MONITOR","WORKSPACE","KEYS","RELEASE","SYSTEM");
            case "OWNER" -> Set.of("MEMBERS","BILLING","MONITOR","WORKSPACE","KEYS","RELEASE");
            case "MAINTAINER" -> Set.of("WORKSPACE","MONITOR","KEYS","RELEASE");
            case "OPERATOR" -> Set.of("MONITOR","WORKSPACE","KEYS");
            case "VIEWER" -> Set.of("MONITOR");
            case "FINANCE" -> Set.of("BILLING");
            default -> Set.of();
        };
    }

    private boolean valid(String value,int limit){
        return value!=null&&!value.isBlank()&&value.length()<=limit&&value.chars().noneMatch(Character::isISOControl);
    }

    /** 管理预览和写入校验共享可分配角色，保留历史维护角色供查询。 */
    private static final List<String> ASSIGNABLE = List.of("VIEWER","FINANCE","OPERATOR","OWNER");

    private List<Map<String,Object>> managed(Principal user,String code){
        var projects=tenants.scopes(user.getName()).stream().filter(x->code.equals(x.get("tenant"))&&
          Set.of("PLATFORM","OWNER").contains(x.get("role"))).toList();
        Api.require(!projects.isEmpty(),FORBIDDEN);
        return projects;
    }

    /** 角色能力独立于成员生效时间，项目与版本取自同一事务快照。 */
    @GetMapping("/tenancy/{code}")
    @Transactional(readOnly=true,isolation=org.springframework.transaction.annotation.Isolation.REPEATABLE_READ)
    public Map<String,Object> detail(Principal user,@PathVariable String code){
        var projects=managed(user,code);
        var scope=projects.getFirst();
        var builtins=new LinkedHashMap<String,List<String>>();
        for(String role:ASSIGNABLE)
            builtins.put(role,permissions(Map.of("role",role)).stream().sorted().toList());
        builtins.put("MAINTAINER",permissions(Map.of("role","MAINTAINER")).stream().sorted().toList());
        return Map.of("scope",scope,"builtins",builtins,
            "projects",projects.stream().map(p->Map.of("id",p.get("id"),"name",p.get("name"))).toList(),
            "members",tenants.members(code),"roles",tenants.roles(code),"enterprise",Enterprise.enabled(),
            "casdoor",AuthPlatform.local(),"centralMonitor",shadow.enforced(code),"events",tenants.events(code));
    }

    /** 只预览所管理租户的实际生效项目，跨账号不能代替本人请求中央裁决。 */
    @GetMapping("/tenancy/{code}/preview")
    @Transactional(readOnly=true,isolation=org.springframework.transaction.annotation.Isolation.REPEATABLE_READ)
    public Map<String,Object> preview(Principal user,@PathVariable String code,@RequestParam String login){
        managed(user,code);
        Api.require(tenants.members(code).stream().anyMatch(m->login.equals(m.get("login"))),FORBIDDEN);
        var projects=tenants.scopes(login).stream().filter(p->code.equals(p.get("tenant"))).toList();
        for(var project:projects)project.put("permissions",permissions(project).stream().sorted().toList());
        return Map.of("projects",projects,"central",shadow.enforced(code));
    }

    public record Provision(String code,String title,String project,BigDecimal budget){}
    private int project(String code,String name,BigDecimal budget){
        Api.require(valid(name,60)&&budget!=null&&budget.signum()>0&&budget.scale()<=7&&budget.compareTo(BigDecimal.valueOf(100000))<0,BAD_REQUEST);
        try{return tenants.createProject(code,name.strip(),budget);}
        catch(org.springframework.dao.DuplicateKeyException e){throw new org.springframework.web.server.ResponseStatusException(CONFLICT);}
    }

    private long audit(String code,int p,String actor,String action,String subject){
        String id=UUID.randomUUID().toString();
        tenants.record(code,actor,action,subject,id);
        return store.change(p,actor,action,id);
    }

    /** 只允许平台管理员开通付费项目。创建失败整笔回滚。 */
    @PostMapping(value="/tenancy",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> create(Principal user,@RequestBody Provision body){
        Api.require(Enterprise.isPlatform(user.getName()),FORBIDDEN);
        Api.require(body.code!=null&&body.code.matches("[a-z][a-z0-9-]{1,31}")&&valid(body.title,60),BAD_REQUEST);
        Api.require(tenants.createTenant(body.code,body.title.strip())==1,CONFLICT);
        int p=project(body.code,body.project,body.budget);
        return Map.of("project",p,"version",audit(body.code,p,user.getName(),"TENANT_CREATE",body.project));
    }

    public record Grant(long version,String action,String login,String role,Integer project,Instant expires,String name,BigDecimal budget,
                        List<Integer> projects,Instant starts,List<String> actions,Integer hours,String subject){}

    /** 不允许通过角色组合委派系统权限、负责人权限或跨项目权限。 */
    private String actions(Grant g){
        Api.require(valid(g.name,60)&&g.hours!=null&&g.hours>=1&&g.hours<=720&&g.actions!=null&&!g.actions.isEmpty(),BAD_REQUEST);
        var allowed=Set.of("WORKSPACE","MONITOR","BILLING","KEYS","RELEASE",
                "KEY_ISSUE","KEY_ROTATE","KEY_REVOKE","MODEL_CREATE","MODEL_PUBLISH");
        var a=new TreeSet<String>();
        for(String item:g.actions)Api.require(item!=null&&allowed.contains(item)&&a.add(item),BAD_REQUEST);
        if(a.stream().anyMatch(x->x.startsWith("KEY")||x.startsWith("MODEL_")||x.equals("RELEASE")))a.add("WORKSPACE");
        if(a.contains("WORKSPACE"))a.add("MONITOR");
        return String.join(",",a);
    }
    /** 空值表示全租户，空数组、重复 ID 和歧义输入均拒绝。 */
    private String projects(Grant g){
        if(g.projects==null)return g.project==null?null:g.project.toString();
        Api.require(g.project==null&&!g.projects.isEmpty()&&g.projects.size()<=500,BAD_REQUEST);
        var ids=new TreeSet<Integer>();
        for(Integer id:g.projects)Api.require(id!=null&&id>0&&ids.add(id),BAD_REQUEST);
        return String.join(",",ids.stream().map(Object::toString).toList());
    }
    /** 所有成员及生命周期修改先锁住租户版本。撤权和密钥撤销在一个事务里提交。 */
    @PostMapping(value="/tenancy/{code}",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> change(Principal user,@PathVariable String code,@RequestBody Grant g){
        String actor=user.getName();
        boolean root=Enterprise.isPlatform(actor);
        var scope=managed(user,code).getFirst();
        int p=((Number)scope.get("id")).intValue();
        Api.require(g.action!=null,BAD_REQUEST);
        Api.require(((Number)scope.get("version")).longValue()==g.version,CONFLICT);
        Api.require(tenants.advance(code,g.version)==1,CONFLICT);
        var result=new HashMap<String,Object>();
        String subject=code,action=g.action;
        int revoked=0;
        switch(action){
            case "PROJECT" -> {
                Api.require(root&&Boolean.TRUE.equals(scope.get("enabled")),FORBIDDEN);
                p=project(code,g.name,g.budget);
                subject=g.name;
                result.put("project",p);
            }
            case "SUSPEND","ENABLE" -> {
                Api.require(root&&!Set.of("alpha","beta").contains(code),FORBIDDEN);
                boolean enable="ENABLE".equals(action);
                Api.require(tenants.disable(code,enable)==1,CONFLICT);
                if(!enable)revoked=tenants.revoke(code,null);
            }
            case "ROLE","DELETE_ROLE" -> {
                Api.require(Boolean.TRUE.equals(scope.get("enabled")),FORBIDDEN);
                Api.require(g.role!=null&&g.role.matches("C_[A-Z][A-Z0-9_]{0,29}"),BAD_REQUEST);
                if("ROLE".equals(action)){
                    String grants=actions(g);
                    Api.require(tenants.saveRole(code,g.role,g.name.strip(),grants,g.hours)==1,CONFLICT);
                    revoked=tenants.revokeRole(code,g.role);
                    subject=g.role+" "+grants+" "+g.hours+"h";
                }else{
                    Api.require(tenants.deleteRole(code,g.role)==1,CONFLICT);
                    subject=g.role;
                }
            }
            case "CREATE","ASSIGN","REMOVE","FEDERATE" -> {
                Api.require(!AuthPlatform.local() || !"CREATE".equals(action),FORBIDDEN);
                Api.require(Boolean.TRUE.equals(scope.get("enabled")),FORBIDDEN);
                Api.require(g.login!=null&&g.login.matches("[a-z][a-z0-9_.-]{2,39}"),BAD_REQUEST);
                Api.require(!Set.of("admin","team","viewer","finance").contains(g.login)&&!actor.equals(g.login),FORBIDDEN);
                var existing=tenants.members(code).stream().filter(x->g.login.equals(x.get("login"))).findFirst();
                Api.require(root||(!"OWNER".equals(g.role)&&existing.stream().noneMatch(m->"OWNER".equals(m.get("role")))),FORBIDDEN);
                if("REMOVE".equals(action)){
                    Api.require(tenants.remove(code,g.login)==1,CONFLICT);
                }else{
                    Api.require(g.role!=null&&(ASSIGNABLE.contains(g.role)||tenants.roles(code).stream().anyMatch(x->g.role.equals(x.get("code")))),BAD_REQUEST);
                    Api.require(!"OWNER".equals(g.role)||(g.project==null&&g.projects==null&&g.starts==null&&g.expires==null),BAD_REQUEST);
                    Api.require(g.expires==null||g.expires.isAfter(Instant.now()),BAD_REQUEST);
                    Api.require(g.starts==null||g.expires==null||g.expires.isAfter(g.starts),BAD_REQUEST);
                    var ids=projects(g);
                    if("CREATE".equals(action)||"FEDERATE".equals(action)){
                        byte[] bytes=new byte[24];random.nextBytes(bytes);
                        String secret=Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
                        Api.require(tenants.account(g.login,new BCryptPasswordEncoder().encode(secret))==1,CONFLICT);
                        if("FEDERATE".equals(action)){
                            Api.require(root&&Enterprise.enabled(),FORBIDDEN);
                            Api.require(valid(g.subject,255),BAD_REQUEST);
                            Api.require(!Enterprise.reserved(g.subject),FORBIDDEN);
                            Api.require(tenants.bind(Enterprise.issuer(),g.subject,g.login)==1,CONFLICT);
                        }else result.put("password",secret);
                    }
                    Api.require(tenants.assign(code,g.login,g.role,ids,g.starts==null?null:g.starts.toString(),g.expires==null?null:g.expires.toString())==1,CONFLICT);
                    action+="_"+g.role;
                }
                if(existing.isPresent())revoked=tenants.revoke(code,g.login);
                subject=g.login;
            }
            default -> throw new org.springframework.web.server.ResponseStatusException(BAD_REQUEST);
        }
        result.put("revoked",revoked);
        result.put("version",audit(code,p,actor,action,subject));
        return result;
    }
}
