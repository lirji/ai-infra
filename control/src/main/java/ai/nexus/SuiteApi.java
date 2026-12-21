package ai.nexus;

import java.util.*;
import java.security.Principal;
import java.math.BigDecimal;
import java.time.*;
import org.springframework.transaction.annotation.*;
import org.springframework.web.bind.annotation.*;
import static org.springframework.http.HttpStatus.*;

/** 项目恢复策略双人审批，按服务器实际环境隔离。跨项目成本和请求统计仅管理员可见。 */
@RestController
@RequestMapping("/admin/v1/projects/{p}/suite")
public class SuiteApi {
    static final String ENV=PolicyService.ENV;
    private final AuthorizationService authorization;
    private final SuiteMapper db;
    private final Store store;
    private final FleetMapper fleet;
    private final GovernanceMapper gov;

    public SuiteApi(AuthorizationService authorization,SuiteMapper db,Store store,FleetMapper fleet,GovernanceMapper gov){
        this.authorization=authorization;this.db=db;this.store=store;this.fleet=fleet;this.gov=gov;
    }
    private void admin(Principal user,int p){
        AccessChecks.require(Enterprise.isPlatform(user.getName()),FORBIDDEN);
        authorization.permit(user,p,AuthorizationService.Action.WORKSPACE,false);
    }
    private String access(Principal user,int p,boolean lock){
        String role=authorization.permit(user,p,AuthorizationService.Action.RELEASE,lock);
        if(lock)AccessChecks.require(fleet.lock(p)!=null,NOT_FOUND);
        return role;
    }
    private static boolean reviewer(String role){return Set.of("PLATFORM","OWNER").contains(role);}
    private int version(int p){return ((Number)db.plan(p,ENV).get("version")).intValue();}

    /** 仅展示本项目、本运行环境的申请与审核结果。 */
    @GetMapping("/recovery")
    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ)
    public Object recovery(Principal user,@PathVariable int p){
        String role=access(user,p,false);
        return Map.of("env",ENV,"login",user.getName(),"reviewer",reviewer(role),
            "plan",db.plan(p,ENV),"requests",db.requests(p,ENV),"rollbacks",db.rollbacks(p));
    }
    /** 申请只写草案，不能直接改变灰度行为。 */
    @PostMapping(value="/recovery",headers="X-Nexus=console")
    @Transactional
    public void submit(Principal user,@PathVariable int p,@RequestBody RecoveryPlan r){
        access(user,p,true);
        AccessChecks.require(r.samples()>=3 && r.samples()<=20 && r.failures()>=1 && r.failures()<=r.samples() &&
            r.cooldown()>=0 && r.cooldown()<=1440 && r.monthly()!=null && r.monthly().scale()<=6 &&
            r.monthly().signum()>=0 && r.monthly().compareTo(BigDecimal.TEN.pow(10))<0,BAD_REQUEST);
        AccessChecks.require(r.version()==version(p),CONFLICT);
        String id=db.submit(p,ENV,user.getName(),r);
        AccessChecks.require(id!=null,CONFLICT);
        store.change(p,user.getName(),"RECOVERY_SUBMIT",id);
    }
    /** 禁止自审、重复审批、跨环境审批、撤权后批准和覆盖新版本。 */
    @PostMapping(value="/recovery/{id}",headers="X-Nexus=console")
    @Transactional
    public void decide(Principal user,@PathVariable int p,@PathVariable UUID id,@RequestParam String decision){
        AccessChecks.require(reviewer(access(user,p,true)),FORBIDDEN);
        AccessChecks.require(Set.of("APPROVED","REJECTED").contains(decision),BAD_REQUEST);
        String author=db.author(p,ENV,id.toString());
        AccessChecks.require(author!=null,CONFLICT);
        AccessChecks.require(!user.getName().equals(author),FORBIDDEN);
        if("APPROVED".equals(decision))authorization.permit(()->author,p,AuthorizationService.Action.RELEASE,false);
        AccessChecks.require(db.decide(p,ENV,id.toString(),user.getName(),decision,version(p))==1,CONFLICT);
        store.change(p,user.getName(),"RECOVERY_"+decision,id.toString());
    }
    private static final Set<String> REMEDIES=Set.of("ROLLBACK","CAPACITY","ACCESS","QUOTA","PROVIDER","POOL","RETRY_LATER");
    /** 记录已执行的操作与人工结论，拒绝任意文本、重复记录和不存在的请求。 */
    @PostMapping(value="/knowledge",headers="X-Nexus=console")
    @Transactional
    public void remember(Principal user,@PathVariable int p,@RequestBody IncidentNote entry){
        admin(user,p);
        authorization.permit(user,p,AuthorizationService.Action.WORKSPACE,true);
        AccessChecks.require(entry.request()!=null && entry.remedy()!=null && REMEDIES.contains(entry.remedy())
            && entry.outcome()!=null && Set.of("RESOLVED","PERSISTING").contains(entry.outcome()),BAD_REQUEST);
        String id=db.note(p,ENV,user.getName(),entry);
        AccessChecks.require(id!=null,CONFLICT);
        store.change(p,user.getName(),"INCIDENT_NOTE",id);
    }

    /** 经验只在本项目、当前工作区检索。 */
    @GetMapping("/knowledge")
    public Object knowledge(Principal user,@PathVariable int p){
        admin(user,p);
        return db.notes(p,ENV);
    }

    private static void duration(int days){
        AccessChecks.require(Set.of(30,90,180,365).contains(days),BAD_REQUEST);
    }
    /** 归档以投递时间为准，不暴露凭据或原始请求内容。 */
    @GetMapping("/archive")
    public Object archive(Principal user,@PathVariable int p,@RequestParam int days){
        admin(user,p);
        duration(days);
        return Map.of("workspace",ENV,"project",p,"days",days,"events",db.archive(p,days,false));
    }
    public record Batch(String workspace,int days,List<String> sequences){}
    /** 先锁定并比对整个批次，再原子清理已投递副本；审计、用量、待投递事件不参与。 */
    @PostMapping(value="/archive/prune",headers="X-Nexus=console")
    @Transactional(timeout=5)
    public Object prune(Principal user,@PathVariable int p,@RequestBody Batch batch){
        admin(user,p);
        authorization.permit(user,p,AuthorizationService.Action.WORKSPACE,true);
        duration(batch.days);
        AccessChecks.require(ENV.equals(batch.workspace)&&batch.sequences!=null&&!batch.sequences.isEmpty()&&batch.sequences.size()<=500,BAD_REQUEST);
        var ids=db.archive(p,batch.days,true).stream().map(r->r.get("seq").toString()).toList();
        AccessChecks.require(ids.equals(batch.sequences),CONFLICT);
        int count=db.prune(p,batch.days,ids.stream().map(Long::valueOf).toList());
        AccessChecks.require(count==ids.size(),CONFLICT);
        store.change(p,user.getName(),"EVENT_ARCHIVE",UUID.randomUUID().toString());
        return Map.of("removed",count);
    }

    /** 全局模型、节点及项目比较使用同一查询窗口。 */
    @GetMapping("/board")
    public Object board(Principal user,@PathVariable int p){
        admin(user,p);
        return db.compare();
    }
    /** 运维问答、用量热图与模型雷达使用同一份项目统计，仅管理员可读。 */
    @GetMapping("/insights")
    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ,timeout=6)
    public Object insights(Principal user,@PathVariable int p){
        admin(user,p);
        return Map.of("rows",db.insights(p),"quality",db.drift(p),"rollbacks",db.rollbacks(p),"now",Instant.now());
    }

    /** 最近一日按五分钟回放，空档由前端明确标为无记录。 */
    @GetMapping("/history")
    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ,timeout=6)
    public Object history(Principal user,@PathVariable int p){
        admin(user,p);
        return Map.of("timeline",db.timeline(p),"traces",gov.traces(p,""),"changes",gov.changes(p),
            "drift",db.drift(p),"tuning",db.tuning(p),"reports",db.reports(p),
            "simulation",db.simulation(p),"limits",fleet.settings(p),"env",ENV);
    }
    /** 按 UTC 月核对账单，审批预警线不能替代网关实际预算。 */
    @GetMapping("/cost")
    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ,timeout=6)
    public Object cost(Principal user,@PathVariable int p,@RequestParam(required=false) String month){
        admin(user,p);
        YearMonth now=YearMonth.now(ZoneOffset.UTC);
        String selected=month==null?now.toString():month;
        AccessChecks.require(selected.matches("[0-9]{4}-(0[1-9]|1[0-2])") && selected.compareTo(now.toString())<=0 &&
            selected.compareTo(now.minusMonths(35).toString())>=0,BAD_REQUEST);
        String first=selected+"-01";
        return Map.of("month",selected,"rows",db.expenses(p,first),"top",db.high(p,first),
            "billing",db.reconcile(p,first),"plan",db.plan(p,ENV),"limits",fleet.settings(p),
            "daily",db.reports(p),"now",Instant.now(),"env",ENV);
    }
}
