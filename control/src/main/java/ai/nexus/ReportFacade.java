package ai.nexus;

import java.security.Principal;
import java.util.*;
import org.springframework.stereotype.Service;
import static org.springframework.http.HttpStatus.*;

/** 工作区和运营报表的读取入口。业务权限与查询快照集中管理，写入仍由对应业务事务负责。 */
@Service
public class ReportFacade {
    private final ReportingService reports;
    private final AuthorizationService authorization;
    private final OpsMapper data;
    private final DashboardReads reads;

    ReportFacade(ReportingService reports,AuthorizationService authorization,OpsMapper data,DashboardReads reads){
        this.reads=reads;
        this.reports=reports;
        this.authorization=authorization;
        this.data=data;
    }

    /** 兼容入口也要做中央裁剪。网络调用和预算文件读取都在本地读事务之外。 */
    public byte[] workspace(Principal user,int p,int page,String trace,ReportingService.View view,Long micros,UUID after){
        var kind=view==ReportingService.View.HOME && page==0 && trace==null && micros==null && after==null
            ?DashboardReads.View.HOME:DashboardReads.View.INDIVIDUAL;
        return reads.read(user.getName(),p,kind,()->{
            var snapshot=kind==DashboardReads.View.HOME?ReportFields.home(reports.home(user,p)):reports.snapshot(user,p,page,trace,view,micros,after);
            return workspaceFields(user,view,snapshot);
        });
    }

    private Map<String,Object> workspaceFields(Principal user,ReportingService.View view,ReportingService.WorkspaceSnapshot snapshot){
        var fields=new LinkedHashMap<>(snapshot.fields());
        fields.put("projects",view==ReportingService.View.ALL
            ?authorization.effectiveProjects(user,snapshot.localProjects(),AuthorizationService.ProjectView.WORKSPACE)
            :List.of());
        fields.put("billingActive",PolicyService.billingActive());
        return fields;
    }

    /** 仅在项目监控授权通过后读取，节点状态限平台管理员。 */
    public LiveReport live(Principal user,int p){
        authorization.monitor(user,p,"live");
        return reports.live(p,Enterprise.isPlatform(user.getName()));
    }
    /** 费用页没有其他筛选条件。其余页面仍独立鉴权、独立查询。 */
    public byte[] report(Principal user,int p,String area){
        if("billing".equals(area))
            return reads.read(user.getName(),p,DashboardReads.View.BILLING,()->ReportFields.billing(reports.billing(user,p)));
        return reads.encode(reports.report(user,p,area));
    }

    /** 将明细限制在同一项目、一个自然周期内。多取一行判断是否还有下一页。 */
    public Map<String,Object> lines(Principal user,int p,
        String span,java.time.LocalDate start,
        String filter,int page,String cursor){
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
        String scope="billing/"+p+"/"+span+"/"+start+"/"+filter;
        var after=PageCursor.billing(cursor,scope,start,end);
        var rows=data.lines(p,start,end,filter,after==null?(page-1)*8:0,after);
        var result=new LinkedHashMap<String,Object>();
        result.put("rows",rows.subList(0,Math.min(rows.size(),8)));
        result.put("more",rows.size()>8);
        if(rows.size()>8){
            var last=rows.get(7);
            result.put("next",PageCursor.next(scope,last.get("billed"),last.get("model"),last.get("kind")));
        }
        return result;
    }
}
