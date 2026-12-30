package ai.nexus;

import java.math.BigDecimal;
import java.security.Principal;
import java.util.*;
import org.springframework.transaction.annotation.*;
import org.springframework.web.bind.annotation.*;
import static org.springframework.http.HttpStatus.*;

/** 聚合真实项目决策、评测和配额；配置变更与审计在同一事务提交。 */
@RestController
@RequestMapping("/admin/v1/projects/{p}/platform")
public class PlatformApi {
    private final AuthorizationService authorization;
    private final PlatformMapper data;
    private final FleetMapper fleet;
    private final Store store;
    private final ImpactService impact;
    private final SampleCatalog samples;
    public PlatformApi(AuthorizationService authorization,PlatformMapper data,FleetMapper fleet,Store store,SampleCatalog samples,ImpactService impact){
        this.impact=impact;
        this.samples=samples;
        this.authorization=authorization;this.data=data;this.fleet=fleet;this.store=store;
    }
    private void admin(Principal user,int p){
        authorization.access(user,p);
        AccessChecks.require(Enterprise.isPlatform(user.getName()),FORBIDDEN);
        AccessChecks.require(fleet.lock(p)!=null,NOT_FOUND);
    }
    /** 一次读取统一快照；共享节点信息和提示词正文仅管理员可见。 */
    @GetMapping
    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ)
    public Map<String,Object> summary(Principal user,@PathVariable int p){
        authorization.access(user,p);
        boolean admin=Enterprise.isPlatform(user.getName());
        return Map.of("nodes",admin?data.nodes():List.of(),"policy",data.policy(p),
            "decisions",data.decisions(p),"sources",data.sources(p),"keys",admin?data.keys(p):List.of(),
            "prompts",admin?data.prompts(p):List.of(),"scores",data.scores(p),"datasets",data.datasets(p),
            "budget",fleet.settings(p),"admin",admin);
    }
    /** 合成题库按运行与类别分页，避免传输整个题库。 */
    @GetMapping("/cases")
    public org.springframework.http.ResponseEntity<List<Map<String,Object>>> cases(Principal user,@PathVariable int p,
            @RequestParam UUID run,@RequestParam String category,@RequestParam(defaultValue="1") int page,
            @RequestParam(required=false) String cursor){
        var result=samples.page(user,p,run,category,page,cursor);
        var response=org.springframework.http.ResponseEntity.ok();
        if(result.next()!=null)response.header("X-Nexus-Next",result.next());
        return response.body(result.rows());
    }
    public record Policy(int version,int gap,BigDecimal cutoff,Boolean shadow,int warning,UUID run){}
    /** 比较版本，拒绝覆盖其他管理员的修改。 */
    @PostMapping(value="/policy",headers="X-Nexus=console")
    @Transactional
    public void policy(Principal user,@PathVariable int p,@RequestBody Policy r){
        admin(user,p);
        AccessChecks.require(r.shadow!=null&&r.gap>=0&&r.gap<=20&&r.warning>=1&&r.warning<=100&&r.cutoff!=null&&r.cutoff.scale()<=4
            &&r.cutoff.compareTo(new BigDecimal("0.75"))>=0&&r.cutoff.compareTo(BigDecimal.ONE)<=0,BAD_REQUEST);
        AccessChecks.require(data.archive(p,r.version)==1,CONFLICT);
        AccessChecks.require(data.configure(p,r.version,r.gap,r.cutoff,r.shadow,r.warning,r.run==null?null:r.run.toString())==1,CONFLICT);
        store.change(p,user.getName(),"ROUTING_POLICY",UUID.randomUUID().toString());
    }
    /** 只接受当前版本和目标编号。旧评测失效时，由发布 SQL 拒绝恢复并回滚归档。 */
    @PostMapping(value="/policy/restore",headers="X-Nexus=console")
    @Transactional
    public void restore(Principal user,@PathVariable int p,@RequestParam int version,@RequestParam int target){
        admin(user,p);
        var old=data.snapshot(p,target);
        AccessChecks.require(old!=null && target<version,CONFLICT);
        policy(user,p,new Policy(version,old.gap(),old.cutoff(),old.shadow(),old.warning(),
            old.run()==null?null:UUID.fromString(old.run())));
    }
    public record Template(int version,String body,int percent,UUID impactId){}
    /** 发布新版本。回滚通过重发历史正文完成，不改写旧记录。 */
    @PostMapping(value="/prompt",headers="X-Nexus=console")
    @Transactional
    public void prompt(Principal user,@PathVariable int p,@RequestBody Template r){
        authorization.permit(user,p,AuthorizationService.Action.RELEASE,true);
        admin(user,p);
        AccessChecks.require(r.body!=null&&!r.body.isBlank()&&r.body.length()<=1200&&r.percent>=1&&r.percent<=100,BAD_REQUEST);
        impact.consume(user,p,r.impactId(),"PROMPT",r.body.strip(),r.percent);
        AccessChecks.require(data.publish(p,r.version,r.body.strip(),r.percent,user.getName())==1,CONFLICT);
        store.change(p,user.getName(),"PROMPT_PUBLISH",UUID.randomUUID().toString());
    }
    public record Limit(UUID id,BigDecimal previous,BigDecimal amount){}
    /** 凭证预算只允许管理员修改，和项目准入使用同一把行锁。 */
    @PostMapping(value="/cap",headers="X-Nexus=console")
    @Transactional
    public void cap(Principal user,@PathVariable int p,@RequestBody Limit r){
        admin(user,p);
        AccessChecks.require(r.id!=null&&r.previous!=null&&r.amount!=null&&r.amount.signum()>=0&&r.amount.scale()<=7
            &&r.amount.compareTo(new BigDecimal("99999.9999999"))<=0,BAD_REQUEST);
        AccessChecks.require(data.cap(p,r.id.toString(),r.previous,r.amount)==1,CONFLICT);
        store.change(p,user.getName(),"KEY_BUDGET",r.id.toString());
    }
}
