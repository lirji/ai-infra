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
    private final AuthorizationService authorization;
    private final TrendSnapshot trends;
    private final SessionStore sessions;
    private final PlatformMapper platform;
    private final ObjectMapper json=new ObjectMapper().enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    public GovernanceApi(GovernanceMapper db,Store store,FleetMapper fleet,AuthorizationService authorization,TrendSnapshot trends,PlatformMapper platform,SessionStore sessions){
        this.sessions=sessions;
        this.platform=platform;
        this.trends=trends;
        this.db=db;this.store=store;this.fleet=fleet;this.authorization=authorization;
    }
    private void admin(Principal user,int p,boolean write){
        AccessChecks.require(Enterprise.isPlatform(user.getName()),FORBIDDEN);
        authorization.permit(user,p,"WORKSPACE",write);
        if(write)AccessChecks.require(fleet.lock(p)!=null,NOT_FOUND);
    }

    /** Basic 管理请求没有浏览器会话，使用不会匹配 32 字节摘要的空值。 */
    private byte[] current(jakarta.servlet.http.HttpServletRequest req){
        return req.getAttribute(ConsoleSessions.PATH) instanceof byte[] fp ? fp : new byte[0];
    }
    /** 仅管理员可查看工作区的未到期会话。 */
    @GetMapping(BASE+"/sessions")
    public Object sessions(Principal user,@PathVariable int p,jakarta.servlet.http.HttpServletRequest req){
        admin(user,p,false);
        return sessions.active(current(req));
    }
    /** 在同一事务中撤销会话并写入操作审计。 */
    @PostMapping(value=BASE+"/sessions/{id}/terminate",headers="X-Nexus=console")
    @Transactional
    public void terminate(Principal user,@PathVariable int p,@PathVariable UUID id,jakarta.servlet.http.HttpServletRequest req){
        admin(user,p,true);
        AccessChecks.require(sessions.terminate(id.toString(),current(req),user.getName()),CONFLICT);
        store.change(p,user.getName(),"SESSION_TERMINATE",id.toString());
    }

    /** 每次重查管理员和当前项目访问权，快照只包含跨项目的匿名汇总。 */
    @GetMapping(BASE+"/trends")
    public Object trends(Principal user,@PathVariable int p,@RequestParam(defaultValue="1440") int minutes){
        admin(user,p,false);
        AccessChecks.require(Set.of(15,60,1440,10080,43200).contains(minutes),BAD_REQUEST);
        return trends.load(minutes);
    }
    /** 管理页面分开读取，避免高频轮询查询历史账单。 */
    @GetMapping(BASE+"/{area}")
    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ)
    public Object read(Principal user,@PathVariable int p,@PathVariable String area){
        admin(user,p,false);
        return switch(area){
            case "flow" -> db.flow(p);
            case "database" -> Map.of("slow",db.slow(),"scans",db.scans());
            case "capacity" -> Map.of("usage",db.capacity(p),"limits",fleet.settings(p));
            case "releases" -> Map.of("versions",db.releases(p),"nodes",platform.nodes(),"changes",db.changes(p));
            case "settings" -> Map.of("history",platform.history(p),"limits",fleet.settings(p),"routing",platform.policy(p),
                "guard",Optional.ofNullable(db.guard(p)).orElse(Map.of()),"changes",db.changes(p));
            case "profiles" -> db.profiles(p);
            case "events" -> Map.of("recent",db.events(p),"queue",db.queueHealth(p));
            case "tickets" -> db.tickets(p);
            case "daily" -> db.daily(p);
            case "changes" -> db.changes(p);
            case "expiry" -> db.expiry(p);
            case "quality" -> db.quality(p);
            case "savings" -> db.savings(p);
            case "guard" -> Map.of("guard",Optional.ofNullable(db.guard(p)).orElse(Map.of()),"events",db.risks(p));
            case "templates" -> db.documents(p,"PROMPT");
            case "datasets" -> db.documents(p,"DATASET");
            case "performance" -> db.report(p);
            case "costs" -> db.costs(p);
            case "cockpit" -> db.cockpit();
            case "diagnosis" -> Map.of("evidence",db.evidence(p),"clusters",db.failures(p),"database",db.database());
            default -> throw new org.springframework.web.server.ResponseStatusException(NOT_FOUND);
        };
    }
    /** 策略聚合独立于授权续期，版本不符时由网关重新获取快照。 */
    @GetMapping(value="/internal/v1/strategies",produces="application/json")
    public String strategies(@RequestHeader("X-Service") String token,@RequestParam long version){
        AccessChecks.service(token);
        String value=db.strategies(version);
        AccessChecks.require(value!=null,CONFLICT);
        return value;
    }

    /** 精确检索请求或链路，不读取用户正文。 */
    @GetMapping(BASE+"/trace/search")
    public Object trace(Principal user,@PathVariable int p,@RequestParam(defaultValue="") String search){
        admin(user,p,false);
        AccessChecks.require(search.isEmpty()||search.matches("(?i)[0-9a-f]{32}|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"),BAD_REQUEST);
        return db.traces(p,search.toLowerCase(Locale.ROOT));
    }

    public record Profile(UUID deployment,int version,int limit,Boolean streaming,Boolean enabled){}
    /** 只允许限制已登记的模型，发布渠道、凭据及真实灰度仍走原审批入口。 */
    @PostMapping(value=BASE+"/profiles",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> profile(Principal user,@PathVariable int p,@RequestBody Profile d){
        admin(user,p,true);
        AccessChecks.require(d.deployment!=null&&d.limit>0&&d.limit<=10000000&&d.version>=0&&d.streaming!=null&&d.enabled!=null,BAD_REQUEST);
        AccessChecks.require(db.profile(p,d)==1,CONFLICT);
        return Map.of("version",store.change(p,user.getName(),"MODEL_PROFILE",d.deployment.toString()));
    }

    public record Guard(int version,String mode,Boolean outbound,Boolean injection,Boolean inspect,
                        int keyRpm,int modelRpm,String allow,String preference){}
    /** 新建必须从零开始，更新必须命中当前版本，策略和审计同时提交。 */
    @PostMapping(value=BASE+"/guard",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> save(Principal user,@PathVariable int p,@RequestBody Guard g){
        admin(user,p,true);
        AccessChecks.require(g.mode!=null&&Set.of("OBSERVE","MASK","BLOCK").contains(g.mode)
            &&g.preference!=null&&Set.of("BALANCED","QUALITY","LATENCY","COST").contains(g.preference)
            &&g.outbound!=null&&g.injection!=null&&g.inspect!=null&&g.allow!=null&&g.allow.length()<=512
            &&g.keyRpm>=0&&g.keyRpm<=100000&&g.modelRpm>=0&&g.modelRpm<=100000,BAD_REQUEST);
        if(!g.allow.isEmpty()){
            var models=store.models(p).stream().map(x->x.get("model")).toList();
            AccessChecks.require(Arrays.stream(g.allow.split(",",-1)).allMatch(models::contains),BAD_REQUEST);
        }
        db.guardLock(p,true);
        var old=db.guard(p);
        AccessChecks.require((old==null?0:((Number)old.get("version")).intValue())==g.version,CONFLICT);
        AccessChecks.require(db.save(p,g)==1,CONFLICT);
        return Map.of("version",store.change(p,user.getName(),"GATEWAY_GUARD",UUID.randomUUID().toString()));
    }

    public record Document(String kind,String name,int version,String body){}
    /** 同一数据集内按规范化题面去重，禁止训练与留出共用同一题。 */
    private void validateData(String body){
        try{
            var rows=json.readTree(body);
            AccessChecks.require(rows.isArray()&&!rows.isEmpty()&&rows.size()<=200,BAD_REQUEST);
            var seen=new HashSet<String>();
            for(var row:rows){
                String q=row.path("question").asText("").strip();
                AccessChecks.require(row.path("question").isTextual()&&!q.isBlank()&&q.length()<=2000&&row.hasNonNull("expected")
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
        AccessChecks.require(d.name!=null&&d.name.matches("[\\p{L}0-9_-]{1,48}")&&d.body!=null&&!d.body.isBlank()
            &&d.kind!=null&&Set.of("PROMPT","DATASET").contains(d.kind)&&d.version>=0,BAD_REQUEST);
        AccessChecks.require(d.body.length()<=("PROMPT".equals(d.kind)?1200:64000),BAD_REQUEST);
        if("DATASET".equals(d.kind))validateData(d.body);
        AccessChecks.require(db.append(p,d,user.getName())==1,CONFLICT);
        store.change(p,user.getName(),"STUDIO_"+d.kind,UUID.randomUUID().toString());
    }

    public record Ticket(int project,UUID owner,String digest,UUID request,String model,int version,String fingerprint){}
    /** 入口间串行核验。重复请求只返回原编号，绝不重放有付费可能的请求。 */
    @PostMapping("/internal/v1/gateway-ticket")
    @Transactional
    public Map<String,String> claim(@RequestHeader("X-Service") String token,@RequestBody Ticket t){
        AccessChecks.service(token);
        AccessChecks.require(t.owner!=null&&t.request!=null&&t.digest!=null&&t.digest.matches("[0-9a-f]{64}")
            &&t.model!=null&&!t.model.isBlank()&&t.model.length()<=128,BAD_REQUEST);
        AccessChecks.require(t.fingerprint==null||t.fingerprint.matches("[0-9a-f]{64}"),BAD_REQUEST);
        // 读锁仅与策略写入互斥。各维度固定顺序取锁，避免无关凭证与预算事务排队。
        db.guardLock(t.project,false);
        var g=db.guard(t.project);
        AccessChecks.require((g==null?0:((Number)g.get("version")).intValue())==t.version,CONFLICT);
        String owner=t.owner.toString();
        if(g!=null&&((Number)g.get("keyRpm")).intValue()>0)db.scopeLock(t.project,"key:"+owner);
        else db.scopeLock(t.project,"idem:"+owner+":"+t.digest);
        if(g!=null&&((Number)g.get("modelRpm")).intValue()>0)db.scopeLock(t.project,"model:"+t.model);
        var prior=db.previous(t.project,owner,t.digest);
        if(prior!=null){
            boolean mismatch=t.fingerprint!=null&&prior.get("fingerprint")!=null&&!t.fingerprint.equals(prior.get("fingerprint"));
            return Map.of("state",mismatch?"MISMATCH":"DUPLICATE","original",prior.get("original").toString());
        }
        if(!db.available(t.project,owner,t.model))return Map.of("state","LIMIT");
        AccessChecks.require(db.claim(t.project,owner,t.digest,t.request.toString(),t.model,t.fingerprint)==1,FORBIDDEN);
        return Map.of("state","OK");
    }

    public record Lookup(int project,UUID owner,UUID request,String digest){}
    /** 请求状态按原始凭证隔离。没有用量不推断为失败，不触发补发。 */
    @PostMapping("/internal/v1/gateway-receipt")
    public Map<String,Object> receipt(@RequestHeader("X-Service") String token,@RequestBody Lookup q){
        AccessChecks.service(token);
        AccessChecks.require(q.owner!=null&&(q.request!=null ^ q.digest!=null)
            &&(q.digest==null||q.digest.matches("[a-f0-9]{64}")),BAD_REQUEST);
        String owner=q.owner.toString();
        String request;
        if(q.request!=null)request=q.request.toString();
        else{
            var ticket=db.previous(q.project,owner,q.digest);
            AccessChecks.require(ticket!=null,NOT_FOUND);
            request=ticket.get("original").toString();
        }
        var result=db.receipt(q.project,owner,request);
        AccessChecks.require(result!=null,NOT_FOUND);
        return result;
    }

    public record Risk(int project,UUID request,String kind,String action){}
    /** 只允许预定义规则编码，不接收原文或凭据。 */
    @PostMapping("/internal/v1/gateway-risk")
    public void risk(@RequestHeader("X-Service") String token,@RequestBody Risk r){
        AccessChecks.service(token);
        AccessChecks.require(r.request!=null&&r.kind!=null&&Set.of("PII","INJECTION","OUTPUT","OUTBOUND","MODEL","LIMIT","DUPLICATE").contains(r.kind)
            &&r.action!=null&&Set.of("MASK","BLOCK","OBSERVE").contains(r.action),BAD_REQUEST);
        db.event(r.project,r.request.toString(),r.kind,r.action);
    }
}
