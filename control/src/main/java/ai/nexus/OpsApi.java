package ai.nexus;

import java.security.Principal;
import java.util.*;
import org.springframework.transaction.annotation.*;
import org.springframework.web.bind.annotation.*;
import static org.springframework.http.HttpStatus.*;

/** 将高频吞吐采样与低频管理报表分离，避免轮询重复加载账本。 */
@RestController
@RequestMapping("/admin/v1/projects/{p}/ops")
public class OpsApi {
    private final ReportFacade reports;
    private final AuthorizationService authorization;
    private final OpsMapper data;
    private final Store store;
    private final AlertService insights;
    public OpsApi(ReportFacade reports,AuthorizationService authorization,OpsMapper data,Store store,AlertService insights) {
        this.authorization=authorization;
        this.reports=reports;this.data=data;this.store=store;this.insights=insights;
    }
    private void admin(Principal user,int p){
        authorization.access(user,p);
        AccessChecks.require(Enterprise.isPlatform(user.getName()),FORBIDDEN);
    }
    /** 分钟聚合不包含正文、令牌或凭证。 */
    @GetMapping("/live")
    public LiveReport live(Principal user,@PathVariable int p) {
        return reports.live(user,p);
    }
    /** 仅管理账号能读取责任人、审计、异常费用与批次明细。 */
    @GetMapping(value="/{area}",produces="application/json")
    public byte[] report(Principal user,@PathVariable int p,@PathVariable String area){
        return reports.report(user,p,area);
    }

    /** 账期明细由统一报表门面校验用户范围和时间边界。 */
    @GetMapping("/billing/lines")
    public Map<String,Object> lines(Principal user,@PathVariable int p,
        @RequestParam String span,@RequestParam java.time.LocalDate start,
        @RequestParam(defaultValue="ALL") String filter,@RequestParam(defaultValue="1") int page,
        @RequestParam(required=false) String cursor){
        return reports.lines(user,p,span,start,filter,page,cursor);
    }

    /** 确认误命中后递增项目缓存版本，旧记录自然过期，拒绝重复提交。 */
    @PostMapping(value="/reject/{id}",headers="X-Nexus=console")
    @Transactional
    public void reject(Principal user,@PathVariable int p,@PathVariable UUID id){
        admin(user,p);
        AccessChecks.require(data.reject(p,id.toString(),user.getName())==1 && data.invalidate(p)==1,CONFLICT);
        store.change(p,user.getName(),"CACHE_REJECT",id.toString());
    }
    public record Entry(UUID id,java.math.BigDecimal usd){}
    public record Group(String digest,String note,List<Entry> items){}
    /** 分摊依据必须来自逐笔凭据，不允许从日合计自动推算。 */
    @Transactional
    @PostMapping(value="/allocate",headers="X-Nexus=console")
    public void allocate(Principal user,@PathVariable int p,@RequestBody Group g) throws Exception{
        admin(user,p);
        AccessChecks.require(valid(g.note,300)&&valid(g.digest,64)&&g.items!=null&&g.items.size()>=2&&g.items.size()<=200,BAD_REQUEST);
        var seen=new HashSet<UUID>();
        for(var x:g.items)AccessChecks.require(x!=null&&x.id!=null&&seen.add(x.id)&&x.usd!=null&&x.usd.signum()>=0&&x.usd.scale()<=9&&x.usd.precision()<=20,BAD_REQUEST);
        var json=new com.fasterxml.jackson.databind.ObjectMapper().writeValueAsString(g.items);
        AccessChecks.require(data.allocate(p,g.digest,g.note,user.getName(),json)==g.items.size(),CONFLICT);
        store.change(p,user.getName(),"GROUP_APPROVE",g.items.getFirst().id.toString());
    }
    public record Exam(String action,String question,String expected,long id){}
    @GetMapping("/lab")
    public Map<String,Object> lab(Principal user,@PathVariable int p){
        admin(user,p);
        return Map.of("sync",data.sync(),"questions",data.questions(p),"jobs",data.jobs(p),"groups",data.groups(p));
    }
    /** 只允许本机研发项目提交公开回归题，题库修改不影响已排队任务。 */
    @Transactional
    @PostMapping(value="/exam",headers="X-Nexus=console")
    public void exam(Principal user,@PathVariable int p,@RequestBody Exam x){
        admin(user,p);
        AccessChecks.require(p==1&&x.action!=null,BAD_REQUEST);
        switch(x.action){
            case "save" -> {
                AccessChecks.require(valid(x.question,512),BAD_REQUEST);
                validateReference(x.expected);
                data.addCase(p,x.question.strip(),x.expected);
            }
            case "retire" -> AccessChecks.require(data.retire(p,x.id)==1,CONFLICT);
            case "run" -> {
                AccessChecks.require(PolicyService.billingActive(),CONFLICT);
                AccessChecks.require(data.enqueue(p)==1,CONFLICT);
            }
            default -> throw new org.springframework.web.server.ResponseStatusException(BAD_REQUEST);
        }
        store.change(p,user.getName(),"EXAM_"+x.action.toUpperCase(Locale.ROOT),UUID.randomUUID().toString());
    }
    public record Regression(String kind,String expected){}
    /** 只接受人工填写的参考答案，保留首次归因，既有题和已撤销题均不可被覆盖。 */
    @Transactional
    @PostMapping(value="/regression/{id}",headers="X-Nexus=console")
    public void regression(Principal user,@PathVariable int p,@PathVariable UUID id,@RequestBody Regression x){
        admin(user,p);
        AccessChecks.require(p==1 && x.kind!=null &&
                java.util.Set.of("RETRIEVAL","REASONING","TOOL","FORMAT").contains(x.kind),BAD_REQUEST);
        validateReference(x.expected);
        AccessChecks.require(data.promote(p,id.toString(),x.kind,x.expected)==1,CONFLICT);
        store.change(p,user.getName(),"EXAM_"+x.kind,id.toString());
    }

    private void validateReference(String expected){
        AccessChecks.require(valid(expected,256),BAD_REQUEST);
        try{
            new com.fasterxml.jackson.databind.ObjectMapper()
                    .enable(com.fasterxml.jackson.databind.DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
                    .readTree(expected);
        }catch(java.io.IOException e){throw new org.springframework.web.server.ResponseStatusException(BAD_REQUEST);}
    }

    public record Review(String note,Integer score,String digest,java.math.BigDecimal usd){}
    /** 终评与费用审批分别复查业务前提，任何冲突均回滚审计。 */
    @PostMapping(value="/review/{kind}/{id}",headers="X-Nexus=console")
    @Transactional
    public void review(Principal user,@PathVariable int p,@PathVariable String kind,@PathVariable UUID id,@RequestBody Review r){
        admin(user,p);
        AccessChecks.require(valid(r.note,300),BAD_REQUEST);
        String actor=user.getName();
        if("answer".equals(kind)){
            AccessChecks.require(r.score!=null&&r.score>=0&&r.score<=2,BAD_REQUEST);
            AccessChecks.require(data.grade(p,id.toString(),actor,r.score,r.note)==1,CONFLICT);
            store.change(p,actor,"ANSWER_REVIEW",id.toString());
        }else{
            AccessChecks.require("charge".equals(kind)&&r.usd!=null&&r.usd.signum()>=0&&r.usd.scale()<=9&&valid(r.digest,64),BAD_REQUEST);
            AccessChecks.require(data.approve(p,id.toString(),actor,r.digest,r.usd,r.note)==1,CONFLICT);
            store.change(p,actor,"CHARGE_APPROVE",id.toString());
        }
    }
    public record Change(String team,String person,int version){}
    /** 归属采用乐观锁，禁止跨项目更新。 */
    @PostMapping(value="/owner/{id}",headers="X-Nexus=console")
    @Transactional
    public void owner(Principal user,@PathVariable int p,@PathVariable UUID id,@RequestBody Change c){
        admin(user,p);
        AccessChecks.require(valid(c.team,60)&&valid(c.person,60)&&c.version>=0,BAD_REQUEST);
        AccessChecks.require(data.assign(p,id.toString(),c.team.strip(),c.person.strip(),c.version)==1,CONFLICT);
        store.change(p,user.getName(),"COST_OWNER",id.toString());
    }
    private boolean valid(String s,int n){return s!=null&&!s.isBlank()&&s.length()<=n&&s.chars().noneMatch(Character::isISOControl);}
    public record Event(UUID id,String rule,String resolution){}
    /** 只接受已注册监控规则，项目和规则共同限定当前未关闭事件。 */
    @PostMapping(value="/incident",headers="X-Nexus=console")
    @Transactional
    public void incident(Principal user,@PathVariable int p,@RequestBody Event event){
        admin(user,p);
        AccessChecks.require(event.id!=null,BAD_REQUEST);
        String id=event.id.toString();
        if(event.resolution==null){
            AccessChecks.require(valid(event.rule,100)&&insights.alerts(user,p,true).stream().anyMatch(r->event.rule.equals(r.get("name"))&&!"inactive".equals(r.get("state"))),CONFLICT);
            AccessChecks.require(data.accept(p,id,event.rule,user.getName())==1,CONFLICT);
            store.change(p,user.getName(),"INCIDENT_ACK",id);
        }else{
            AccessChecks.require(valid(event.resolution,300),BAD_REQUEST);
            AccessChecks.require(data.close(p,id,event.resolution.strip())==1,CONFLICT);
            store.change(p,user.getName(),"INCIDENT_CLOSE",id);
        }
    }
}
