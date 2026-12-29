package ai.nexus;

import java.util.*;
import static ai.nexus.AccessChecks.*;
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
    private final ReportFacade reports;
    private final AuthorizationService authorization;
    private final AuditService audit;
    private final PolicyService policy;
    private final DeploymentService deployments;
    private final ReceiptInbox settlement;
    private final TenantMapper tenants;
    private final PulseReader heartbeat;
    private final Timer pulseQuery,pulseOwner;
    /** 控制器只持有用例服务和当前端点所需依赖。 */
    public Api(Store db,TenantMapper tenants,MeterRegistry meters,PulseReader heartbeat,
            AuthorizationService authorization,ReportFacade reports,AuditService audit,
            PolicyService policy,DeploymentService deployments,ReceiptInbox settlement){
        this.reports=reports;
        this.authorization=authorization;
        this.audit=audit;
        this.policy=policy;
        this.deployments=deployments;
        this.settlement=settlement;
        this.heartbeat=heartbeat;
        this.db=db;
        this.tenants=tenants;
        pulseQuery=meters.timer("nexus.pulse.query");
        pulseOwner=meters.timer("nexus.pulse.owner");
    }
    /** 候选预检只读且每次重新查权，不向浏览器发放发布凭证。 */
    @GetMapping("/admin/v1/projects/{p}/release-readiness")
    public org.springframework.http.ResponseEntity<Map<String,Object>> readiness(Principal user,@PathVariable int p,
            @RequestParam UUID deployment,@RequestParam long expected){
        return org.springframework.http.ResponseEntity.ok().cacheControl(org.springframework.http.CacheControl.noStore())
            .body(deployments.readiness(user,p,deployment,expected));
    }

    /** 发布人员可读取历史指标和阻断原因。 */
    @GetMapping("/admin/v1/projects/{p}/business-reviews")
    public List<Map<String,Object>> reviews(Principal user,@PathVariable int p){
        return deployments.reviews(user,p);
    }
    private static String id(){return UUID.randomUUID().toString();}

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
        require(row!=null && AuthorizationService.permissions(row).contains("WORKSPACE"),HttpStatus.FORBIDDEN);
        var policy=new HashMap<String,Object>();
        for(String key:List.of("version","ack","seen"))policy.put(key,row.get(key));
        return Map.of("policy",policy,"billingActive",pulseOwner.record(PolicyService::billingActive));
    }

    /** 工作区数据在同一快照内读取，不下发验证摘要。 */
    @GetMapping(value="/admin/v1/projects/{p}",produces="application/json")
    public byte[] workspace(Principal user,@PathVariable int p,@RequestParam(defaultValue="0") int page,@RequestParam(required=false) String trace,
            @RequestParam(defaultValue="ALL") ReportingService.View view,
            @RequestParam(required=false) Long micros,@RequestParam(required=false) UUID after){
        return reports.workspace(user,p,page,trace,view,micros,after);
    }

    record Issue(String label,int hours){}
    /** 只在创建时展示随机密钥。 */
    @PostMapping(value="/admin/v1/projects/{p}/keys",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> issue(Principal user,@PathVariable int p,@RequestBody Issue body) throws NoSuchAlgorithmException {
        authorization.permit(user,p,AuthorizationService.Action.KEY_ISSUE,true);
        require(body.label()!=null&&!body.label().isBlank()&&body.label().length()<=48&&body.hours()>=1&&body.hours()<=720,HttpStatus.BAD_REQUEST);
        String key=id(),secret="nx_"+id()+id();
        String digest=HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(secret.getBytes(UTF_8)));
        require(db.issue(p,digest,body.label(),key,body.hours(),user.getName())==1,HttpStatus.FORBIDDEN);
        return Map.of("id",key,"secret",secret,"version",audit.record(p,user,"ISSUE",key));
    }

    /** 调用方已完成新密钥分发后才确认切换。只缩短旧凭证的有效期，不代发或保存明文。 */
    @PostMapping(value="/admin/v1/projects/{p}/keys/{oldId}/transition/{nextId}",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> transition(Principal user,@PathVariable int p,@PathVariable UUID oldId,@PathVariable UUID nextId){
        authorization.permit(user,p,AuthorizationService.Action.KEY_ROTATE,true);
        require(!oldId.equals(nextId),HttpStatus.BAD_REQUEST);
        require(db.transition(p,oldId.toString(),nextId.toString(),user.getName())==1,HttpStatus.CONFLICT);
        return Map.of("version",audit.record(p,user,"KEY_TRANSITION",oldId.toString()));
    }

    /** 撤销与版本递增同事务，重复撤销无副作用。 */
    @PostMapping(value="/admin/v1/projects/{p}/keys/{key}/revoke",headers="X-Nexus=console")
    @Transactional
    public Map<String,Object> revoke(Principal user,@PathVariable int p,@PathVariable UUID key){
        var role=authorization.permit(user,p,AuthorizationService.Action.KEY_REVOKE,true);
        String issuer=(role.equals("OPERATOR")||role.startsWith("C_"))?user.getName():null;
        if(issuer!=null)require(tenants.owns(p,key.toString(),issuer),HttpStatus.FORBIDDEN);
        if(db.revoke(p,key.toString(),issuer)==1) audit.record(p,user,"REVOKE",key.toString());
        return policy.visiblePolicy();
    }

    /** 登记受控模型。 */
    @PostMapping(value="/admin/v1/projects/{p}/models",headers="X-Nexus=console")
    public Map<String,Object> register(Principal user,@PathVariable int p,@RequestBody DeploymentService.Model body){
        return deployments.register(user,p,body);
    }

    /** 发布策略及审计在服务事务内提交。 */
    @PostMapping(value="/admin/v1/projects/{p}/revisions",headers="X-Nexus=console")
    public Map<String,Object> publish(Principal user,@PathVariable int p,@RequestBody DeploymentService.Publish body){
        return deployments.publish(user,p,body);
    }

    /** 兼容全量和分组增量的一致性快照，以数据库语句开始时间为准，过期后不再受理请求。 */
    @GetMapping(value="/internal/v1/snapshots/current",produces="application/json")
    public String snapshot(@RequestHeader("X-Service") String token,@RequestParam(defaultValue="false") boolean rollouts,
                           @RequestParam(defaultValue="false") boolean compact,
                           @RequestParam(required=false) UUID authEpoch,@RequestParam(required=false) UUID routeEpoch){
        service(token);
        return policy.snapshot(rollouts,compact,authEpoch,routeEpoch);
    }
    /** 单网关版本回执。 */
    @PostMapping("/internal/v1/snapshots/acks")
    public void ack(@RequestHeader("X-Service") String token,@RequestParam long version,
                    @RequestParam(required=false) String node){
        service(token);
        policy.ack(node,version);
    }
    /** 联合外键校验凭证及发布版本归属，重复事件须内容一致。 */
    @PostMapping("/internal/v1/usage")
    public void usage(@RequestHeader("X-Service") String token,@RequestBody UsageReceipt event){
        service(token);
        settlement.settle(event);
    }
    @ExceptionHandler(DataIntegrityViolationException.class)
    @ResponseStatus(HttpStatus.CONFLICT)
    public Map<String,String> conflict(){return Map.of("code",AccessChecks.RECORD_CONFLICT);}
}
