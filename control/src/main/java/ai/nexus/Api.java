package ai.nexus;

import java.util.*;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import java.security.*;
import static java.nio.charset.StandardCharsets.UTF_8;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.transaction.annotation.*;
import org.springframework.http.HttpStatus;
import org.springframework.dao.DataIntegrityViolationException;

/** 本地控制面。管理身份来自 Spring Security，项目范围逐次验证。 */
@RestController
public class Api {
    private final Store db;
    private final MonitorShadow shadow;
    private final FleetMapper fleet;
    private final TenantMapper tenants;
    private final PulseReader heartbeat;
    private final Timer pulseQuery,pulseOwner,snapshotQuery;
    /** 按固定阶段记录最近峰值，不使用项目、账号等高基数标签。 */
    public Api(Store db,FleetMapper fleet,TenantMapper tenants,MeterRegistry meters,PulseReader heartbeat,MonitorShadow shadow) {
        this.shadow=shadow;
        this.heartbeat=heartbeat;
        this.db=db; this.fleet=fleet;this.tenants=tenants;
        pulseQuery=meters.timer("nexus.pulse.query");
        pulseOwner=meters.timer("nexus.pulse.owner");
        snapshotQuery=meters.timer("nexus.snapshot.query");
    }

    static void require(boolean ok,HttpStatus code) {
        if (!ok) throw new ResponseStatusException(code);
    }
    void access(Principal user,int p){permit(user,p,"WORKSPACE",false);}
    /** 项目反查租户。涉及密钥和发布时锁定租户，避免与撤权交错。 */
    String permit(Principal user,int p,String action,boolean lock){
        // 先等并发撤权事务结束，再使用新语句的快照读取成员权限。
        if(lock)require(tenants.lockScope(p)!=null,HttpStatus.FORBIDDEN);
        var scope=tenants.role(user.getName(),p);
        require(scope!=null,HttpStatus.FORBIDDEN);
        var grants=TenantApi.permissions(scope);
        // 保留原有整组授权，细分动作只允许对应的写接口。
        require(grants.contains(action) || action.startsWith("KEY_") && grants.contains("KEYS")
                || action.startsWith("MODEL_") && grants.contains("RELEASE"),HttpStatus.FORBIDDEN);
        return (String)scope.get("role");
    }
    /** 记录两种判定的差异，响应始终按当前本地项目授权处理。 */
    void monitor(Principal user,int project,String route){
        var scope=tenants.role(user.getName(),project);
        boolean allowed=scope!=null && TenantApi.permissions(scope).contains("MONITOR");
        shadow.detail(user,project,scope,allowed,route);
        require(allowed,HttpStatus.FORBIDDEN);
    }
    static void service(String value) {
        require(MessageDigest.isEqual(value.getBytes(UTF_8),System.getenv("CONTROL_SERVICE_TOKEN").getBytes(UTF_8)),HttpStatus.FORBIDDEN);
    }
    private static String id(){return UUID.randomUUID().toString();}
    private long audit(int p,Principal user,String action,String target){
        return db.change(p,user.getName(),action,target);
    }

    /** 仅展示策略同步状态及本地预算归属。权限每次重查，不复用历史工作区授权。 */
    @GetMapping("/admin/v1/projects/{p}/pulse")
    public Map<String,Object> pulse(Principal user,@PathVariable int p){
        // 单条 SQL 读取授权和策略，先归还连接再检查预算归属文件。
        Map<String,Object> row;
        try {
            row=pulseQuery.record(()->heartbeat.read(user.getName(),p,"1".equals(System.getenv("NEXUS_LIVE"))));
        } catch(org.springframework.dao.DataAccessException unavailable){
            // 心跳超时不能被当成策略已同步，也不在控制面内重试放大连接压力。
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE,"策略状态暂不可用",unavailable);
        }
        require(row!=null && TenantApi.permissions(row).contains("WORKSPACE"),HttpStatus.FORBIDDEN);
        var policy=new HashMap<String,Object>();
        for(String key:List.of("version","ack","seen"))policy.put(key,row.get(key));
        return Map.of("policy",policy,"billingActive",pulseOwner.record(Api::billingActive));
    }

    /** 归属文件不可读时与网关一致，禁止在快照副本上发起评测。 */
    static boolean billingActive(){
        String role=System.getenv("NEXUS_WORKSPACE"), file=System.getenv("NEXUS_OWNER_FILE");
        if(role==null && file==null)return true;
        if(file==null || !("native".equals(role)||"docker".equals(role)))return false;
        try{return role.equals(java.nio.file.Files.readString(java.nio.file.Path.of(file)).strip());}
        catch(java.io.IOException e){return false;}
    }

    /** 工作区数据在同一快照内读取，不下发验证摘要。 */
    @GetMapping("/admin/v1/projects/{p}")
    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ)
    public Map<String,Object> workspace(Principal user,@PathVariable int p,@RequestParam(defaultValue="0") int page,@RequestParam(required=false) String trace){
        var scope=tenants.role(user.getName(),p);
        var actions=scope==null?Set.<String>of():TenantApi.permissions(scope);
        require(actions.contains("WORKSPACE"),HttpStatus.FORBIDDEN);
        require(trace==null || trace.matches("[0-9a-f]{32}|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"),HttpStatus.BAD_REQUEST);
        require(page>=0 && page<=1000000,HttpStatus.BAD_REQUEST);
        var history=db.history(p);
        var live=history.getFirst();
        if(live.get("baseline")!=null){
            var window=db.window(p,((Number)live.get("revision")).longValue(),SuiteApi.ENV);
            live.put("window",Map.of("samples",window.get("samples"),"failures",window.get("failures")));
            live.put("recovery",Map.of("required",window.get("required"),"threshold",window.get("threshold")));
        }
        return Map.of("live","1".equals(System.getenv("NEXUS_LIVE")),"enabled",System.getenv().getOrDefault("NEXUS_PROVIDER","mock"),"projects",tenants.scopes(user.getName()),
          "models",db.models(p),"keys",actions.stream().anyMatch(x->x.startsWith("KEY"))?db.keys(p):List.of(),"history",history,"policy",visiblePolicy(),
          "usage",db.usage(p,page*20,trace),"totals",db.totals(p),"billingActive",billingActive());
    }

    record Issue(String label,int hours){}
    /** 只在创建时展示随机密钥。 */
    @PostMapping(value="/admin/v1/projects/{p}/keys",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> issue(Principal user,@PathVariable int p,@RequestBody Issue body) throws NoSuchAlgorithmException {
        permit(user,p,"KEY_ISSUE",true);
        require(body.label()!=null&&!body.label().isBlank()&&body.label().length()<=48&&body.hours()>=1&&body.hours()<=720,HttpStatus.BAD_REQUEST);
        String key=id(),secret="nx_"+id()+id();
        String digest=HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(secret.getBytes(UTF_8)));
        require(db.issue(p,digest,body.label(),key,body.hours(),user.getName())==1,HttpStatus.FORBIDDEN);
        return Map.of("id",key,"secret",secret,"version",audit(p,user,"ISSUE",key));
    }

    /** 调用方已完成新密钥分发后才确认切换。只缩短旧凭证的有效期，不代发或保存明文。 */
    @PostMapping(value="/admin/v1/projects/{p}/keys/{oldId}/transition/{nextId}",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> transition(Principal user,@PathVariable int p,@PathVariable UUID oldId,@PathVariable UUID nextId){
        permit(user,p,"KEY_ROTATE",true);
        require(!oldId.equals(nextId),HttpStatus.BAD_REQUEST);
        require(db.transition(p,oldId.toString(),nextId.toString(),user.getName())==1,HttpStatus.CONFLICT);
        return Map.of("version",audit(p,user,"KEY_TRANSITION",oldId.toString()));
    }

    /** 撤销与版本递增同事务，重复撤销无副作用。 */
    @PostMapping(value="/admin/v1/projects/{p}/keys/{key}/revoke",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> revoke(Principal user,@PathVariable int p,@PathVariable UUID key){
        var role=permit(user,p,"KEY_REVOKE",true);
        String issuer=(role.equals("OPERATOR")||role.startsWith("C_"))?user.getName():null;
        if(issuer!=null)require(tenants.owns(p,key.toString(),issuer),HttpStatus.FORBIDDEN);
        if(db.revoke(p,key.toString(),issuer)==1) audit(p,user,"REVOKE",key.toString());
        return visiblePolicy();
    }

    // 真实集群两台网关都确认策略后，才能向控制台报告已同步。
    private Map<String,Object> visiblePolicy(){
        return "1".equals(System.getenv("NEXUS_LIVE"))?db.clusterPolicy():db.policy();
    }

    private static final Set<String> OPENAI_MODELS=Set.of("gpt-4.1-mini","gpt-4.1");

    record Model(String provider,String model){}
    /** 登记受控模型，不能通过管理端修改上游地址。 */
    @PostMapping(value="/admin/v1/projects/{p}/models",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> register(Principal user,@PathVariable int p,@RequestBody Model body){
        permit(user,p,"MODEL_CREATE",true);
        require(!"1".equals(System.getenv("NEXUS_LIVE")) || "openai".equals(body.provider()),HttpStatus.FORBIDDEN);
        boolean mock="mock".equals(body.provider());
        boolean compatible=body.provider()!=null&&Set.of("deepseek","gemini","anthropic").contains(body.provider());
        require(mock || p==1 || (p>2 && "openai".equals(body.provider())),HttpStatus.FORBIDDEN);
        require(body.model()!=null && (mock?body.model().matches("mock-[a-z0-9-]{1,40}"):
            "openai".equals(body.provider())?OPENAI_MODELS.contains(body.model()):
            compatible?body.model().matches("[A-Za-z0-9][A-Za-z0-9._:-]{0,95}")&&body.model().equals(System.getenv(body.provider().toUpperCase(Locale.ROOT)+"_MODEL")):
            body.provider()!=null && body.model().equals(Map.of("bailian","qwen-plus","ollama","qwen3:8b","vllm","nexus-chat","sglang","nexus-chat").get(body.provider()))),HttpStatus.BAD_REQUEST);
        String target=id();
        db.register(p,body.provider(),body.model(),target);
        return Map.of("id",target,"version",audit(p,user,"REGISTER",target));
    }

    record Publish(UUID deployment,long expected,UUID idem,Integer percent){}
    /** 比较并交换。若部署不属于本项目，整个事务回滚。 */
    @PostMapping(value="/admin/v1/projects/{p}/revisions",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> publish(Principal user,@PathVariable int p,@RequestBody Publish body){
        permit(user,p,"MODEL_PUBLISH",true);
        require(body.idem()!=null&&body.deployment()!=null,HttpStatus.BAD_REQUEST);
        int percent=body.percent()==null?100:body.percent();
        require(percent>=1 && percent<=100,HttpStatus.BAD_REQUEST);
        String idem=body.idem().toString(),target=body.deployment().toString();
        var prior=db.previous(p,idem);
        if(prior!=null){
            require(((Number)prior.get("percent")).intValue()==percent && target.equals(prior.get("deployment"))&&((Number)prior.get("revision")).longValue()==body.expected()+1,HttpStatus.CONFLICT);
            return prior;
        }
        // 未开启的外部渠道不能覆盖已有的可用路由。
        var selected=db.models(p).stream().filter(v->target.equals(v.get("id").toString())).findFirst()
            .orElseThrow(()->new ResponseStatusException(HttpStatus.NOT_FOUND));
        require(!"1".equals(System.getenv("NEXUS_LIVE")) || "openai".equals(selected.get("provider")),HttpStatus.FORBIDDEN);
        require("mock".equals(selected.get("provider")) || selected.get("provider").equals(System.getenv("NEXUS_PROVIDER")),HttpStatus.FORBIDDEN);
        // 历史记录可追溯，但当前账号不可用的模型不能再发布。
        require(!"openai".equals(selected.get("provider")) || OPENAI_MODELS.contains(selected.get("model")),HttpStatus.FORBIDDEN);
        require(db.cas(p,body.expected())==1,HttpStatus.CONFLICT);
        if(percent<100)require(db.canaryReady(p,SuiteApi.ENV),HttpStatus.CONFLICT);
        require(db.publish(p,body.expected()+1,target,idem,percent,false)==1,HttpStatus.CONFLICT);
        audit(p,user,percent==100?"PUBLISH":"CANARY",target);
        return db.previous(p,idem);
    }

    /** 兼容全量和分组增量的一致性快照，以数据库语句开始时间为准，过期后不再受理请求。 */
    @GetMapping(value="/internal/v1/snapshots/current",produces="application/json")
    public String snapshot(@RequestHeader("X-Service") String token,@RequestParam(defaultValue="false") boolean rollouts,
                           @RequestParam(defaultValue="false") boolean compact,
                           @RequestParam(required=false) UUID authEpoch,@RequestParam(required=false) UUID routeEpoch){
        service(token);
        // 一条语句拥有同一 MVCC 快照，避免跨多次往返持有连接。只复用匹配的分组，不能自行延长快照有效期。
        String snapshot=snapshotQuery.record(()->db.gatewaySnapshot(rollouts,compact,compact?Objects.toString(authEpoch,null):null,
                compact && rollouts?Objects.toString(routeEpoch,null):null));
        require(snapshot!=null,HttpStatus.SERVICE_UNAVAILABLE);
        return snapshot;
    }
    /** 单网关版本回执。 */
    @PostMapping("/internal/v1/snapshots/acks")
    public void ack(@RequestHeader("X-Service") String token,@RequestParam long version){
        service(token);
        require(db.ack(version)==1,HttpStatus.CONFLICT);
    }
    /** 联合外键校验凭证及发布版本归属，重复事件须内容一致。 */
    @PostMapping("/internal/v1/usage")
    @Transactional
    public void usage(@RequestHeader("X-Service") String token,@RequestBody Map<String,Object> event){
        service(token);
        require(Set.of("CANCELLED","FAILED","UNKNOWN","SUCCEEDED").contains(event.get("outcome"))
            && (event.get("input")==null)==(event.get("output")==null),HttpStatus.BAD_REQUEST);
        // 缓存量是输入的子集，旧网关没有该字段时保留未知状态。
        if(event.get("cached")!=null){
            require(event.get("cached") instanceof Integer cached && cached>=0
                && event.get("input") instanceof Integer input && cached<=input,HttpStatus.BAD_REQUEST);
        }
        require(db.ingest(event)==1,HttpStatus.CONFLICT);
        // 用量事实与释放名额同事务，未知令牌仍占用原始预算。
        Integer actual=event.get("input")==null?null:Math.addExact(((Number)event.get("input")).intValue(),((Number)event.get("output")).intValue());
        fleet.settle(event.get("id").toString(),((Number)event.get("project")).intValue(),actual);
        if(Set.of("FAILED","SUCCEEDED").contains(event.get("outcome"))){
            evaluate(((Number)event.get("project")).intValue(),((Number)event.get("revision")).longValue());
        }
    }
    /** 仅对仍在灰度的版本检查已批准窗口内的明确终态，避免晚到的旧版本故障反复回滚。 */
    private void evaluate(int project,long revision){
        String stable=db.lockCanary(project,revision);
        if(stable==null)return;
        var window=db.window(project,revision,SuiteApi.ENV);
        if(((Number)window.get("samples")).intValue()<((Number)window.get("required")).intValue() ||
           ((Number)window.get("failures")).intValue()<((Number)window.get("threshold")).intValue())return;
        require(db.cas(project,revision)==1,HttpStatus.CONFLICT);
        require(db.publish(project,revision+1,stable,id(),100,true)==1,HttpStatus.CONFLICT);
        db.change(project,"system","AUTO_ROLLBACK",stable);
    }
    @ExceptionHandler(DataIntegrityViolationException.class)
    @ResponseStatus(HttpStatus.CONFLICT)
    public Map<String,String> conflict(){return Map.of("code","record_conflict");}
}
