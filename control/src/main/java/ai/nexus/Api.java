package ai.nexus;

import java.util.*;
import java.security.*;
import java.time.Instant;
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
    private final FleetMapper fleet;
    public Api(Store db,FleetMapper fleet) { this.db=db; this.fleet=fleet; }

    static void require(boolean ok,HttpStatus code) {
        if (!ok) throw new ResponseStatusException(code);
    }
    void access(Principal user,int project) {
        require(project==2 || (project==1 && "admin".equals(user.getName())),HttpStatus.FORBIDDEN);
        require(db.selectById(project)!=null,HttpStatus.NOT_FOUND);
    }
    static void service(String value) {
        require(MessageDigest.isEqual(value.getBytes(UTF_8),System.getenv("CONTROL_SERVICE_TOKEN").getBytes(UTF_8)),HttpStatus.FORBIDDEN);
    }
    private static String id(){return UUID.randomUUID().toString();}
    private long audit(int p,Principal user,String action,String target){
        return db.change(p,user.getName(),action,target);
    }

    /** 工作区数据在同一快照内读取，不下发验证摘要。 */
    @GetMapping("/admin/v1/projects/{p}")
    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ)
    public Map<String,Object> workspace(Principal user,@PathVariable int p,@RequestParam(defaultValue="0") int page,@RequestParam(required=false) String trace){
        access(user,p);
        require(trace==null || trace.matches("[0-9a-f]{32}|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"),HttpStatus.BAD_REQUEST);
        require(page>=0 && page<=1000000,HttpStatus.BAD_REQUEST);
        return Map.of("enabled",System.getenv().getOrDefault("NEXUS_PROVIDER","mock"),"projects",db.selectList(null).stream().filter(x->x.id==2 || user.getName().equals("admin")).toList(),
          "models",db.models(p),"keys",db.keys(p),"history",db.history(p),"policy",db.policy(),
          "usage",db.usage(p,page*20,trace),"totals",db.totals(p));
    }

    record Issue(String label,int hours){}
    /** 只在创建时展示随机密钥。 */
    @PostMapping(value="/admin/v1/projects/{p}/keys",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> issue(Principal user,@PathVariable int p,@RequestBody Issue body) throws NoSuchAlgorithmException {
        access(user,p);
        require(body.label()!=null&&!body.label().isBlank()&&body.label().length()<=48&&body.hours()>=1&&body.hours()<=720,HttpStatus.BAD_REQUEST);
        String key=id(),secret="nx_"+id()+id();
        String digest=HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(secret.getBytes(UTF_8)));
        db.issue(p,digest,body.label(),key,body.hours());
        return Map.of("id",key,"secret",secret,"version",audit(p,user,"ISSUE",key));
    }

    /** 撤销与版本递增同事务，重复撤销无副作用。 */
    @PostMapping(value="/admin/v1/projects/{p}/keys/{key}/revoke",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> revoke(Principal user,@PathVariable int p,@PathVariable UUID key){
        access(user,p);
        if(db.revoke(p,key.toString())==1) audit(p,user,"REVOKE",key.toString());
        return db.policy();
    }

    record Model(String provider,String model){}
    /** 登记受控模型，不能通过管理端修改上游地址。 */
    @PostMapping(value="/admin/v1/projects/{p}/models",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> register(Principal user,@PathVariable int p,@RequestBody Model body){
        access(user,p);
        boolean mock="mock".equals(body.provider());
        require(mock || p==1,HttpStatus.FORBIDDEN);
        require(body.model()!=null && (mock?body.model().matches("mock-[a-z0-9-]{1,40}"):
            body.model().equals(Map.of("openai","gpt-4.1-mini","bailian","qwen-plus","ollama","qwen3:8b","vllm","nexus-chat","sglang","nexus-chat").get(body.provider()))),HttpStatus.BAD_REQUEST);
        String target=id();
        db.register(p,body.provider(),body.model(),target);
        return Map.of("id",target,"version",audit(p,user,"REGISTER",target));
    }

    record Publish(UUID deployment,long expected,UUID idem){}
    /** 比较并交换。若部署不属于本项目，整个事务回滚。 */
    @PostMapping(value="/admin/v1/projects/{p}/revisions",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> publish(Principal user,@PathVariable int p,@RequestBody Publish body){
        access(user,p);
        require(body.idem()!=null&&body.deployment()!=null,HttpStatus.BAD_REQUEST);
        String idem=body.idem().toString(),target=body.deployment().toString();
        var prior=db.previous(p,idem);
        if(prior!=null){
            require(target.equals(prior.get("deployment"))&&((Number)prior.get("revision")).longValue()==body.expected()+1,HttpStatus.CONFLICT);
            return prior;
        }
        // 未开启的外部渠道不能覆盖已有的可用路由。
        var selected=db.models(p).stream().filter(v->target.equals(v.get("id").toString())).findFirst()
            .orElseThrow(()->new ResponseStatusException(HttpStatus.NOT_FOUND));
        require("mock".equals(selected.get("provider")) || selected.get("provider").equals(System.getenv("NEXUS_PROVIDER")),HttpStatus.FORBIDDEN);
        require(db.cas(p,body.expected())==1,HttpStatus.CONFLICT);
        require(db.publish(p,body.expected()+1,target,idem)==1,HttpStatus.NOT_FOUND);
        audit(p,user,"PUBLISH",target);
        return db.previous(p,idem);
    }

    /** 全量一致性快照，以控制面时间为准，过期后不再受理请求。 */
    @GetMapping("/internal/v1/snapshots/current")
    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ)
    public Map<String,Object> snapshot(@RequestHeader("X-Service") String token){
        service(token);
        return Map.of("version",db.policy().get("version"),"rules",fleet.policies(),"routes",db.routes(),"keys",db.keys(0),
            "until",Instant.now().getEpochSecond()+15);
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
    }
    @ExceptionHandler(DataIntegrityViolationException.class)
    @ResponseStatus(HttpStatus.CONFLICT)
    public Map<String,String> conflict(){return Map.of("code","record_conflict");}
}
