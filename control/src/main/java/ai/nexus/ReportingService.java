package ai.nexus;

import java.util.*;
import java.security.Principal;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import static ai.nexus.AccessChecks.require;

/** 按页面组装同一快照内的工作区数据。旧客户端继续使用全量响应。 */
@Service
public class ReportingService {
    enum View { ALL,HOME,MODELS,KEYS,USAGE,SHELL }
    private final Store db;
    private final TenantMapper tenants;
    private final OpsMapper ops;
    private final AuthorizationService authorization;
    private static final com.fasterxml.jackson.databind.ObjectMapper JSON=new com.fasterxml.jackson.databind.ObjectMapper();
    ReportingService(Store db,TenantMapper tenants,OpsMapper ops,AuthorizationService authorization){
        this.authorization=authorization;
        this.db=db;
        this.tenants=tenants;
        this.ops=ops;
    }

    /** 查询前已完成中央授权判断，数据库只需一次往返。 */
    LiveReport live(int p,boolean admin){
        try{
            return JSON.readValue(ops.live(p,admin),LiveReport.class);
        }catch(java.io.IOException invalid){
            throw new IllegalStateException("监控汇总无法解析",invalid);
        }
    }

    /** 质量和治理明细共用当前事务快照。 */
    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ)
    public Map<String,Object> report(Principal user,int p,String area){
        authorization.access(user,p);
        if("quality".equals(area))return Map.of("experiments",ops.experiments(p),"review",Enterprise.isPlatform(user.getName())?ops.review(p):List.of(),"result",Objects.toString(ops.report(p),"{}"),"routes",ops.routes(p),"versions",ops.feedback(p));
        AccessChecks.require(Enterprise.isPlatform(user.getName()),HttpStatus.FORBIDDEN);
        return switch(area){
          case "access" -> Map.of("owners",ops.owners(p),"history",ops.history(p));
          case "incidents" -> Map.of("diagnostics",ops.diagnostics(p),"incidents",ops.incidents(p),"dead",ops.dead(p));
          default -> throw new org.springframework.web.server.ResponseStatusException(HttpStatus.NOT_FOUND);
        };
    }
    record BillingRows(String summary,List<Map<String,Object>> accepted,List<Map<String,Object>> anomalies) {}

    /** 权限、金额和异常必须来自同一快照。仅把数据库读取留在事务里。 */
    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ)
    public BillingRows billing(Principal user,int p){
        authorization.permit(user,p,AuthorizationService.Action.BILLING,false);
        return new BillingRows(ops.billing(p),ops.accepted(p),ops.anomalies(p));
    }

    record HomeRows(boolean real,Map<String,Object> policy,Map<String,Object> route) {}

    /** 本地数据和未裁剪的项目范围同一快照读取，由门面在事务提交后完成中央权限计算。 */
    record WorkspaceSnapshot(List<Map<String,Object>> localProjects,Map<String,Object> fields) {}

    /** 固定首页先核对权限并读取策略，再一次取回发布与近期用量。保留原有时间精度和空字段。 */
    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ)
    public HomeRows home(Principal user,int p){
        boolean real="1".equals(System.getenv("NEXUS_LIVE"));
        var scope=tenants.pulse(user.getName(),p,real);
        require(scope!=null && AuthorizationService.permissions(scope).contains("WORKSPACE"),HttpStatus.FORBIDDEN);
        var policy=new HashMap<String,Object>();
        for(String field:List.of("version","ack","seen"))policy.put(field,scope.get(field));
        var route=db.home(p);
        rollout(p,route);
        return new HomeRows(real,policy,route);
    }

    private void rollout(int p,Map<String,Object> live){
        if(live.get("baseline")==null)return;
        var window=db.window(p,((Number)live.get("revision")).longValue(),PolicyService.ENV);
        live.put("window",Map.of("samples",window.get("samples"),"failures",window.get("failures")));
        live.put("recovery",Map.of("required",window.get("required"),"threshold",window.get("threshold")));
    }

    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ)
    public WorkspaceSnapshot snapshot(Principal user,int p,int page,String trace,View view,Long micros,UUID after){
        var scope=tenants.role(user.getName(),p);
        var actions=scope==null?Set.<String>of():AuthorizationService.permissions(scope);
        require(actions.contains("WORKSPACE"),HttpStatus.FORBIDDEN);
        require(trace==null || trace.matches("[0-9a-f]{32}|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"),HttpStatus.BAD_REQUEST);
        require(page>=0 && page<=1000000,HttpStatus.BAD_REQUEST);
        boolean full=view==View.ALL;
        boolean usage=full||view==View.USAGE||view==View.HOME;
        boolean models=full||view==View.MODELS;
        require((micros==null)==(after==null) && (micros==null ||
              (trace==null && usage && micros>=0 && micros<=9007199254740991L)),HttpStatus.BAD_REQUEST);
        var history=db.history(p,models?50:1);
        var live=history.getFirst();
        if(models||view==View.HOME)rollout(p,live);
        boolean real="1".equals(System.getenv("NEXUS_LIVE"));
        return new WorkspaceSnapshot(full?tenants.scopes(user.getName()):List.of(),Map.of("live",real,"enabled",System.getenv().getOrDefault("NEXUS_PROVIDER","mock"),
          "models",models?db.models(p):List.of(),
          "keys",(full||view==View.KEYS)&&actions.stream().anyMatch(x->x.startsWith("KEY"))?db.keys(p):List.of(),
          "history",history,"policy",real?db.clusterPolicy():db.policy(),
          "usage",usage?db.usage(p,micros==null?page*20:0,trace,micros,Objects.toString(after,null),view==View.HOME?5:20):List.of(),
          "totals",usage?db.totals(p):Map.of()));
    }
}
