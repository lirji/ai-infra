package ai.nexus;

import java.util.*;
import java.security.Principal;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import static ai.nexus.AccessChecks.require;

/** 受控模型登记、幂等发布和版本比较交换。 */
@Service
public class DeploymentService {
    private final Store db;
    private final ImpactService impact;
    private final AuditService audit;
    private final AuthorizationService authorization;
    DeploymentService(Store db,AuditService audit,AuthorizationService authorization,ImpactService impact){
        this.impact=impact;
        this.db=db;
        this.audit=audit;
        this.authorization=authorization;
    }

    private static final Set<String> OPENAI_MODELS=Set.of("gpt-4.1-mini","gpt-4.1");

    /** 本地专用模型以发布别名提供服务，禁止调用方自选推理服务器。 */
    private static final Set<String> LOCAL_TASKS=Set.of("embedding-default","rerank-default","vision-default","asr-default","tts-default");

    record Model(String provider,String model){}
    /** 登记受控模型，不能通过管理端修改上游地址。 */
    @Transactional
    public Map<String,Object> register(Principal user,int p,Model body){
        authorization.permit(user,p,AuthorizationService.Action.MODEL_CREATE,true);
        require(!"1".equals(System.getenv("NEXUS_LIVE")) || "openai".equals(body.provider()),HttpStatus.FORBIDDEN);
        boolean mock="mock".equals(body.provider());
        boolean compatible=body.provider()!=null&&Set.of("deepseek","gemini","anthropic").contains(body.provider());
        require(mock || p==1 || (p>2 && "openai".equals(body.provider())),HttpStatus.FORBIDDEN);
        require(body.model()!=null && (mock?body.model().matches("mock-[a-z0-9-]{1,40}"):
            "openai".equals(body.provider())?OPENAI_MODELS.contains(body.model()):
            compatible?body.model().matches("[A-Za-z0-9][A-Za-z0-9._:-]{0,95}")&&body.model().equals(System.getenv(body.provider().toUpperCase(Locale.ROOT)+"_MODEL")):
            body.provider()!=null && Set.of("vllm","sglang").contains(body.provider()) && LOCAL_TASKS.contains(body.model()) ||
            body.provider()!=null && body.model().equals(Map.of("bailian","qwen-plus","ollama","qwen3:8b","vllm","nexus-chat","sglang","nexus-chat").get(body.provider()))),HttpStatus.BAD_REQUEST);
        String target=UUID.randomUUID().toString();
        db.register(p,body.provider(),body.model(),target);
        return Map.of("id",target,"version",audit.record(p,user,"REGISTER",target));
    }

    /** 返回该项目最近的评测趋势，不接受客户端写入审批结论。 */
    public List<Map<String,Object>> reviews(Principal user,int p){
        authorization.permit(user,p,AuthorizationService.Action.RELEASE,false);
        return db.businessReviews(p);
    }

    /** 返回业务门禁诊断。写入时仍须在项目行锁内单独复核。 */
    public Map<String,Object> readiness(Principal user,int p,UUID deployment,long expected){
        authorization.permit(user,p,AuthorizationService.Action.RELEASE,false);
        Map<String,Object> row;
        try {
            row=db.readiness(p,deployment.toString());
        } catch(org.springframework.dao.DataAccessException unavailable) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE);
        }
        require(row!=null,HttpStatus.NOT_FOUND);
        require(((Number)row.get("revision")).longValue()==expected,HttpStatus.CONFLICT);
        var checks=new ArrayList<Map<String,Object>>();
        for(String code:List.of("LIVE_AGE","SANDBOX_AGE","LIVE_EVIDENCE","PORTFOLIO","LINKED_EVIDENCE")){
            checks.add(Map.of("code",code,"status",Boolean.TRUE.equals(row.get(code))?"PASS":"HOLD"));
        }
        return Map.of("schema","release-readiness/1","project",p,"expected",expected,
            "deployment",deployment,"baseline",row.get("baseline"),"scope","MODEL_PROMOTION",
            "eligibleForReview",Boolean.TRUE.equals(row.get("LINKED_EVIDENCE")),"checks",checks);
    }

    record Publish(UUID deployment,long expected,UUID idem,Integer percent,UUID impactId){}
    /** 比较并交换。若部署不属于本项目，整个事务回滚。 */
    @Transactional
    public Map<String,Object> publish(Principal user,int p,Publish body){
        authorization.permit(user,p,AuthorizationService.Action.MODEL_PUBLISH,true);
        require(body.idem()!=null&&body.deployment()!=null,HttpStatus.BAD_REQUEST);
        int percent=body.percent()==null?100:body.percent();
        require(percent>=1 && percent<=100,HttpStatus.BAD_REQUEST);
        String idem=body.idem().toString(),target=body.deployment().toString();
        var prior=db.previous(p,idem);
        if(prior!=null){
            require(((Number)prior.get("percent")).intValue()==percent && target.equals(prior.get("deployment"))&&((Number)prior.get("revision")).longValue()==body.expected()+1,HttpStatus.CONFLICT);
            impact.verifyReplay(p,body.expected(),body.impactId());
            return prior;
        }
        // 未开启的外部渠道不能覆盖已有的可用路由。
        var selected=db.models(p).stream().filter(v->target.equals(v.get("id").toString())).findFirst()
            .orElseThrow(()->new ResponseStatusException(HttpStatus.NOT_FOUND));
        require(!"1".equals(System.getenv("NEXUS_LIVE")) || "openai".equals(selected.get("provider")),HttpStatus.FORBIDDEN);
        require("mock".equals(selected.get("provider")) || selected.get("provider").equals(System.getenv("NEXUS_PROVIDER")),HttpStatus.FORBIDDEN);
        // 历史记录可追溯，但当前账号不可用的模型不能再发布。
        require(!"openai".equals(selected.get("provider")) || OPENAI_MODELS.contains(selected.get("model")),HttpStatus.FORBIDDEN);
        impact.consume(user,p,body.impactId(),"MODEL",target,percent);
        require(db.cas(p,body.expected())==1,HttpStatus.CONFLICT);
        // 在项目行锁内复核。仅初始模拟路由建档和灰度撤回可免评测，失败回滚 CAS。
        if ("openai".equals(selected.get("provider")) && !db.businessReady(p,body.expected(),target,percent))
            throw new ResponseStatusException(HttpStatus.PRECONDITION_FAILED,"需要有效的业务双跑评测");
        if(percent<100)require(db.canaryReady(p,PolicyService.ENV),HttpStatus.CONFLICT);
        require(db.publish(p,body.expected()+1,target,idem,percent,false)==1,HttpStatus.CONFLICT);
        require(db.recordRelease(p,body.expected()+1)==1,HttpStatus.CONFLICT);
        audit.record(p,user,percent==100?"PUBLISH":"CANARY",target);
        return db.previous(p,idem);
    }
}
