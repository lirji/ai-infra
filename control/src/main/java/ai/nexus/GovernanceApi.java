package ai.nexus;

import java.security.Principal;
import java.util.*;
import com.fasterxml.jackson.databind.*;
import org.springframework.transaction.annotation.*;
import org.springframework.web.bind.annotation.*;
import static org.springframework.http.HttpStatus.*;

/** 项目策略、研发工作室和共享准入。外部客户端无法访问内部路径。 */
@RestController
public class GovernanceApi {
    private static final String BASE="/admin/v1/projects/{p}/governance";
    private final GovernanceMapper db;
    private final Store store;
    private final FleetMapper fleet;
    private final Api api;
    private final ObjectMapper json=new ObjectMapper().enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    public GovernanceApi(GovernanceMapper db,Store store,FleetMapper fleet,Api api){
        this.db=db;this.store=store;this.fleet=fleet;this.api=api;
    }
    private void admin(Principal user,int p,boolean write){
        Api.require("admin".equals(user.getName()),FORBIDDEN);
        api.permit(user,p,"WORKSPACE",write);
        if(write)Api.require(fleet.lock(p)!=null,NOT_FOUND);
    }

    /** 管理页面分开读取，避免高频轮询查询历史账单。 */
    @GetMapping(BASE+"/{area}")
    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ)
    public Object read(Principal user,@PathVariable int p,@PathVariable String area){
        admin(user,p,false);
        return switch(area){
            case "guard" -> Map.of("guard",Optional.ofNullable(db.guard(p)).orElse(Map.of()),"events",db.risks(p));
            case "templates" -> db.documents(p,"PROMPT");
            case "datasets" -> db.documents(p,"DATASET");
            case "performance" -> db.report(p);
            case "costs" -> db.costs(p);
            case "diagnosis" -> Map.of("clusters",db.failures(p),"database",db.database());
            default -> throw new org.springframework.web.server.ResponseStatusException(NOT_FOUND);
        };
    }
    public record Guard(int version,String mode,Boolean outbound,Boolean injection,Boolean inspect,
                        int keyRpm,int modelRpm,String allow,String preference){}
    /** 新建必须从零开始，更新必须命中当前版本，策略和审计同时提交。 */
    @PostMapping(value=BASE+"/guard",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> save(Principal user,@PathVariable int p,@RequestBody Guard g){
        admin(user,p,true);
        Api.require(g.mode!=null&&Set.of("OBSERVE","MASK","BLOCK").contains(g.mode)
            &&g.preference!=null&&Set.of("BALANCED","QUALITY","LATENCY","COST").contains(g.preference)
            &&g.outbound!=null&&g.injection!=null&&g.inspect!=null&&g.allow!=null&&g.allow.length()<=512
            &&g.keyRpm>=0&&g.keyRpm<=100000&&g.modelRpm>=0&&g.modelRpm<=100000,BAD_REQUEST);
        if(!g.allow.isEmpty()){
            var models=store.models(p).stream().map(x->x.get("model")).toList();
            Api.require(Arrays.stream(g.allow.split(",",-1)).allMatch(models::contains),BAD_REQUEST);
        }
        var old=db.guard(p);
        Api.require((old==null?0:((Number)old.get("version")).intValue())==g.version,CONFLICT);
        Api.require(db.save(p,g)==1,CONFLICT);
        return Map.of("version",store.change(p,user.getName(),"GATEWAY_GUARD",UUID.randomUUID().toString()));
    }

    public record Document(String kind,String name,int version,String body){}
    /** 同一数据集内按规范化题面去重，禁止训练与留出共用同一题。 */
    private void validateData(String body){
        try{
            var rows=json.readTree(body);
            Api.require(rows.isArray()&&!rows.isEmpty()&&rows.size()<=200,BAD_REQUEST);
            var seen=new HashSet<String>();
            for(var row:rows){
                String q=row.path("question").asText("").strip();
                Api.require(row.path("question").isTextual()&&!q.isBlank()&&q.length()<=2000&&row.hasNonNull("expected")
                    &&Set.of("DEV","HOLDOUT").contains(row.path("split").asText())
                    &&seen.add(java.text.Normalizer.normalize(q,java.text.Normalizer.Form.NFKC)
                        .replaceAll("\\s+","").toLowerCase(Locale.ROOT)),BAD_REQUEST);
            }
        }catch(java.io.IOException e){throw new org.springframework.web.server.ResponseStatusException(BAD_REQUEST);}
    }
    /** 版本只允许追加，恢复历史内容也会生成一个新版本。 */
    @PostMapping(value=BASE+"/documents",headers="X-Nexus=console")
    @Transactional
    public void append(Principal user,@PathVariable int p,@RequestBody Document d){
        admin(user,p,true);
        Api.require(d.name!=null&&d.name.matches("[\\p{L}0-9_-]{1,48}")&&d.body!=null&&!d.body.isBlank()
            &&d.kind!=null&&Set.of("PROMPT","DATASET").contains(d.kind)&&d.version>=0,BAD_REQUEST);
        Api.require(d.body.length()<=("PROMPT".equals(d.kind)?1200:64000),BAD_REQUEST);
        if("DATASET".equals(d.kind))validateData(d.body);
        Api.require(db.append(p,d,user.getName())==1,CONFLICT);
        store.change(p,user.getName(),"STUDIO_"+d.kind,UUID.randomUUID().toString());
    }

    public record Ticket(int project,UUID owner,String digest,UUID request,String model,int version){}
    /** 入口间串行核验。重复请求只返回原编号，绝不重放有付费可能的请求。 */
    @PostMapping("/internal/v1/gateway-ticket")
    @Transactional
    public Map<String,String> claim(@RequestHeader("X-Service") String token,@RequestBody Ticket t){
        Api.service(token);
        Api.require(t.owner!=null&&t.request!=null&&t.digest!=null&&t.digest.matches("[0-9a-f]{64}")
            &&t.model!=null&&!t.model.isBlank()&&t.model.length()<=128,BAD_REQUEST);
        Api.require(fleet.lock(t.project)!=null,FORBIDDEN);
        var g=db.guard(t.project);
        Api.require((g==null?0:((Number)g.get("version")).intValue())==t.version,CONFLICT);
        db.clean(t.project);
        String owner=t.owner.toString();
        String prior=db.previous(t.project,owner,t.digest);
        if(prior!=null)return Map.of("state","DUPLICATE","original",prior);
        if(!db.available(t.project,owner,t.model))return Map.of("state","LIMIT");
        Api.require(db.claim(t.project,owner,t.digest,t.request.toString(),t.model)==1,FORBIDDEN);
        return Map.of("state","OK");
    }

    public record Risk(int project,UUID request,String kind,String action){}
    /** 只允许预定义规则编码，不接收原文或凭据。 */
    @PostMapping("/internal/v1/gateway-risk")
    public void risk(@RequestHeader("X-Service") String token,@RequestBody Risk r){
        Api.service(token);
        Api.require(r.request!=null&&r.kind!=null&&Set.of("PII","INJECTION","OUTPUT","OUTBOUND","MODEL","LIMIT","DUPLICATE").contains(r.kind)
            &&r.action!=null&&Set.of("MASK","BLOCK","OBSERVE").contains(r.action),BAD_REQUEST);
        db.event(r.project,r.request.toString(),r.kind,r.action);
    }
}
