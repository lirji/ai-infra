package ai.nexus;

import java.util.*;
import java.math.BigDecimal;
import java.security.Principal;
import org.springframework.http.HttpStatus;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

/** 路由策略、共享配额与隔离实验入口。 */
@RestController
public class FleetApi {
    private final FleetMapper fleet;
    private final Store db;
    private final Api api;
    private final RestClient gateway;
    public FleetApi(FleetMapper fleet,Store db,Api api) {
        this.fleet=fleet;
        this.db=db;
        this.api=api;
        var factory=new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(500);
        factory.setReadTimeout(4200);
        gateway=RestClient.builder().baseUrl("http://127.0.0.1:19102/internal/")
            .requestFactory(factory).defaultHeader("X-Service",System.getenv("CONTROL_SERVICE_TOKEN")).build();
    }

    public record Rules(String strategy,int a,int b,int c,int rpm,int tpm,int parallel,boolean strict,long generation,BigDecimal daily_usd){}
    public record Hold(UUID id,int project,int budget,long generation,int revision,int output,UUID key){}

    /** 查询可选向量库状态，向量库离线不影响其它成本报表。 */
    @GetMapping("/admin/v1/projects/{p}/vectors")
    public Map<?,?> vectorStatus(Principal user,@PathVariable int p){
        api.access(user,p);
        try {
            return gateway.get().uri("vectors?project="+p).retrieve().body(Map.class);
        } catch(RestClientException e){
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE);
        }
    }

    /** 一次读取项目设置和真实探针结果。网关故障不影响配置查询。 */
    @GetMapping("/admin/v1/projects/{p}/fleet")
    public Map<String,Object> fleet(Principal user,@PathVariable int p){
        api.access(user,p);
        var result=new HashMap<String,Object>();
        result.put("settings",fleet.settings(p));
        boolean admin=Enterprise.isPlatform(user.getName());
        result.put("admin",admin);
        // 集群观测由独立控制器原子刷新，Web 进程不接触 kubeconfig。
        var file=java.nio.file.Path.of(".local","cluster.json");
        if (admin && java.nio.file.Files.isRegularFile(file)){
            try {
                if (java.nio.file.Files.size(file)<65536)
                    result.put("cluster",new com.fasterxml.jackson.databind.ObjectMapper().readTree(file.toFile()));
            } catch(java.io.IOException ignored) {
                result.put("cluster",Map.of("phase","UNAVAILABLE"));
            }
        }
        result.put("runs",fleet.runs(p));
        var metal=java.nio.file.Path.of(".local","metal.json");
        if (admin && java.nio.file.Files.isRegularFile(metal)){
            try{
                if(java.nio.file.Files.size(metal)<65536)
                    result.put("metal",new com.fasterxml.jackson.databind.ObjectMapper().readTree(metal.toFile()));
            } catch(java.io.IOException ignored){
                // 合成实验尚未写完时保留其他实时数据。
            }
        }
        try {
            result.put("nodes",gateway.get().uri("nodes?project="+p).retrieve().body(List.class));
        } catch(RestClientException e) {
            result.put("nodes",List.of());
        }
        return result;
    }

    /** 仅管理员可调配额，保存与快照时钟同步提交。 */
    @Transactional
    @PostMapping(value="/admin/v1/projects/{p}/fleet",headers="X-Nexus=console")
    public Map<String,Object> change(Principal user,@PathVariable int p,@RequestBody Rules r){
        api.access(user,p);
        Api.require(Enterprise.isPlatform(user.getName()),HttpStatus.FORBIDDEN);
        Api.require(r.strategy()!=null && Set.of("round","least","prefix","adaptive").contains(r.strategy())
            && List.of(r.a(),r.b(),r.c()).stream().allMatch(x->x>=0&&x<=100)
            && r.a()+r.b()+r.c()>0 && r.rpm()>0 && r.rpm()<=100000 && r.tpm()>0 && r.tpm()<=100000000
            && r.parallel()>0 && r.parallel()<=16,HttpStatus.BAD_REQUEST);
        // 旧客户端未提供上限时保留已保存的值，不能隐式关闭预算。
        var cap=r.daily_usd();
        Api.require(p<=2||cap==null||cap.signum()>0,HttpStatus.BAD_REQUEST);
        Api.require(cap==null || (cap.signum()>=0 && cap.stripTrailingZeros().scale()<=7
            && cap.compareTo(new BigDecimal("99999.9999999"))<=0),HttpStatus.BAD_REQUEST);
        Api.require(fleet.update(p,r.strategy(),r.a(),r.b(),r.c(),r.rpm(),r.tpm(),r.parallel(),r.strict(),r.generation(),cap)==1,HttpStatus.CONFLICT);
        db.change(p,user.getName(),"FLEET",UUID.randomUUID().toString());
        return fleet.settings(p);
    }

    /** 复用项目锁，将缓存命中与普通预留串行计入分钟窗口。 */
    @PostMapping("/internal/v1/cache-hit")
    @Transactional(timeout=2)
    public void cacheHit(@RequestHeader("X-Service") String token,@RequestBody Hold h) {
        Api.service(token);
        Api.require(h.id()!=null && fleet.lock(h.project())!=null,HttpStatus.BAD_REQUEST);
        Api.require(fleet.cacheHit(h.id().toString(),h.project(),h.generation())==1,HttpStatus.TOO_MANY_REQUESTS);
    }

    /** 在短事务内锁定单个项目，禁止重复授予同一个请求。 */
    @PostMapping("/internal/v1/reserve")
    @Transactional(timeout=2)
    public void reserve(@RequestHeader("X-Service") String token,@RequestBody Hold h) {
        Api.service(token);
        Api.require(h.id()!=null && h.budget()>0 && h.output()>=0 && h.output()<=h.budget() && fleet.lock(h.project())!=null,HttpStatus.BAD_REQUEST);
        Api.require(!"1".equals(System.getenv("NEXUS_LIVE"))||h.key()!=null,HttpStatus.BAD_REQUEST);
        Api.require(fleet.acquire(h.id().toString(),h.project(),h.budget(),h.generation(),h.revision(),h.output(),h.key()==null?null:h.key().toString())==1,HttpStatus.TOO_MANY_REQUESTS);
    }

    /** 仅释放未调用生成模型的预留，保留一分钟请求计数。 */
    @PostMapping("/internal/v1/release-unused")
    @Transactional(timeout=2)
    public void releaseUnused(@RequestHeader("X-Service") String token,@RequestBody Hold h){
        Api.service(token);
        Api.require(h.id()!=null && fleet.lock(h.project())!=null,HttpStatus.BAD_REQUEST);
        Api.require(fleet.releaseUnused(h.id().toString(),h.project())==1,HttpStatus.CONFLICT);
    }

    /** 仅运行固定规模的本地模拟实验，不接受外部地址和任意提示词。 */
    @PostMapping(value="/admin/v1/projects/{p}/lab",headers="X-Nexus=console")
    public Map<String,String> run(Principal user,@PathVariable int p){
        Api.require(!"1".equals(System.getenv("NEXUS_LIVE")),HttpStatus.FORBIDDEN);
        api.access(user,p);
        String id=UUID.randomUUID().toString();
        try {
            String payload=gateway.post().uri("experiment").retrieve().body(String.class);
            fleet.save(id,p,user.getName(),payload);
            return Map.of("id",id);
        } catch(RestClientException e) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE);
        }
    }
}
