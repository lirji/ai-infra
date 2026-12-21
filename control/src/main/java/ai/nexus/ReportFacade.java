package ai.nexus;

import java.security.Principal;
import java.util.*;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.*;
import static org.springframework.http.HttpStatus.*;

/** 工作区和运营报表的读取入口。业务权限与查询快照集中管理，写入仍由对应业务事务负责。 */
@Service
public class ReportFacade {
    private final ReportingService reports;
    private final AuthorizationService authorization;
    private final OpsMapper data;
    private final PlatformMapper platform;

    ReportFacade(ReportingService reports,AuthorizationService authorization,OpsMapper data,PlatformMapper platform){
        this.reports=reports;
        this.authorization=authorization;
        this.data=data;
        this.platform=platform;
    }

    /** 兼容入口也要做中央裁剪。网络调用和预算文件读取都在本地读事务之外。 */
    public Map<String,Object> workspace(Principal user,int p,int page,String trace,ReportingService.View view,Long micros,UUID after){
        var snapshot=reports.snapshot(user,p,page,trace,view,micros,after);
        var fields=new LinkedHashMap<>(snapshot.fields());
        fields.put("projects",view==ReportingService.View.ALL
            ?authorization.effectiveProjects(user,snapshot.localProjects(),AuthorizationService.ProjectView.WORKSPACE)
            :List.of());
        fields.put("billingActive",PolicyService.billingActive());
        return fields;
    }

    /** 仅在项目监控授权通过后读取，节点状态限平台管理员。 */
    public Map<String,Object> live(Principal user,int p){
        authorization.monitor(user,p,"live");
        return Map.of("points",data.points(p),"lanes",data.lanes(p),"patterns",data.patterns(p),
          "clusters",data.clusters(p),"matches",data.matches(p),"savings",data.savings(p),"nodes",Enterprise.isPlatform(user.getName())?platform.nodes():List.of());
    }
    /** 各明细共用当前事务快照，账务只要求独立的财务权限。 */
    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ)
    public Map<String,Object> report(Principal user,int p,String area){
        if("billing".equals(area))authorization.permit(user,p,AuthorizationService.Action.BILLING,false);else authorization.access(user,p);
        if("quality".equals(area))return Map.of("experiments",data.experiments(p),"review",Enterprise.isPlatform(user.getName())?data.review(p):List.of(),"result",Objects.toString(data.report(p),"{}"),"routes",data.routes(p),"versions",data.feedback(p));
        if (!"billing".equals(area))AccessChecks.require(Enterprise.isPlatform(user.getName()),FORBIDDEN);
        return switch(area){
          case "billing" -> reports.billing(p);
          case "access" -> Map.of("owners",data.owners(p),"history",data.history(p));
          case "incidents" -> Map.of("diagnostics",data.diagnostics(p),"incidents",data.incidents(p),"dead",data.dead(p));
          default -> throw new org.springframework.web.server.ResponseStatusException(NOT_FOUND);
        };
    }
    /** 将明细限制在同一项目、一个自然周期内。多取一行判断是否还有下一页。 */

    public Map<String,Object> lines(Principal user,int p,
        String span,java.time.LocalDate start,
        String filter,int page){
        authorization.permit(user,p,AuthorizationService.Action.BILLING,false);
        AccessChecks.require(page>=1 && page<=1000000 && Set.of("ALL","EXCEPTION","INCOMPLETE","DIFFERENCE").contains(filter),BAD_REQUEST);
        java.time.LocalDate end=switch(span){
            case "day" -> start.plusDays(1);
            case "week" -> {
                AccessChecks.require(start.getDayOfWeek()==java.time.DayOfWeek.MONDAY,BAD_REQUEST);
                yield start.plusWeeks(1);
            }
            case "month" -> {
                AccessChecks.require(start.getDayOfMonth()==1,BAD_REQUEST);
                yield start.plusMonths(1);
            }
            default -> throw new org.springframework.web.server.ResponseStatusException(BAD_REQUEST);
        };
        var rows=data.lines(p,start,end,filter,(page-1)*8);
        return Map.of("rows",rows.subList(0,Math.min(rows.size(),8)),"more",rows.size()>8);
    }
}
