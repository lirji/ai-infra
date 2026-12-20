package ai.nexus;

import java.security.Principal;
import java.util.*;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import io.micrometer.core.instrument.MeterRegistry;
import org.slf4j.LoggerFactory;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.stereotype.Component;

/** 只观察 MONITOR，不向授权路径返回判定，不跨请求保存用户凭据或范围。 */
@Component
final class MonitorShadow {
    private static final org.slf4j.Logger LOG=LoggerFactory.getLogger(MonitorShadow.class);
    private final String tenant=System.getenv("NEXUS_AUTH_MONITOR_SHADOW");
    private final MonitorScope sdk;
    private final MeterRegistry meters;
    private final Semaphore slots=new Semaphore(2);

    MonitorShadow(Enterprise enterprise,MeterRegistry meters){
        this.meters=meters;
        if(tenant==null){sdk=null;return;}
        if(enterprise.vault==null || !tenant.matches("[a-z][a-z0-9-]{1,31}"))
            throw new IllegalStateException("监控对照要求隔离试点、会话复核和单个本地租户");
        sdk=ServiceLoader.load(MonitorScope.class).findFirst()
            .orElseThrow(()->new IllegalStateException("缺少监控对照 SDK"));
    }

    /** 仅在已复核的请求认证对象上暂存，避免默认诊断输出包含令牌。 */
    private static final class Proof {
        private final String token,member;
        Proof(String token,String member){this.token=token;this.member=member;}
    }

    void attach(org.springframework.security.authentication.UsernamePasswordAuthenticationToken auth,
                String token,String member){
        if(sdk!=null)auth.setDetails(new Proof(token,member));
    }

    void detail(Principal user,int project,Map<String,Object> scope,boolean allowed,String route){
        if(sdk==null || scope==null || !tenant.equals(scope.get("tenant")))return;
        String key=tenant+":"+project;
        compare(user,route,allowed?Set.of(key):Set.of(),key);
    }

    /** 列表一次取完整计划，包含中央允许却未进入本地列表的项目。 */
    void list(Principal user,List<Map<String,Object>> scopes,String route){
        if(sdk==null)return;
        Set<String> local=new HashSet<>();
        for(var scope:scopes)if(tenant.equals(scope.get("tenant")) && TenantApi.permissions(scope).contains("MONITOR"))
            local.add(tenant+":"+scope.get("id"));
        compare(user,route,local,null);
    }

    private void compare(Principal user,String route,Set<String> local,String key){
        Proof proof;
        if(user instanceof JwtAuthenticationToken jwt && jwt.getDetails() instanceof String member)
            proof=new Proof(jwt.getToken().getTokenValue(),member);
        else if(user instanceof Authentication auth && auth.getDetails() instanceof Proof known)proof=known;
        else return;
        long start=System.nanoTime();
        String id=UUID.randomUUID().toString(),result="busy";
        if(slots.tryAcquire()){
            try{
                var plan=sdk.read(proof.token,proof.member,id);
                Set<String> central=new HashSet<>();
                for(String resource:plan.projects())
                    if(key==null?resource.startsWith(tenant+":"):key.equals(resource))central.add(resource);
                long both=local.stream().filter(central::contains).count();
                result=local.equals(central)?"match":both==local.size()?"central_only":
                    both==central.size()?"local_only":"mixed";
                LOG.info("monitor-shadow route={} result={} request={} decision={} tenant={} target={} policy={} directory={} local={} central={} both={} micros={}",
                    route,result,id,plan.decisionId(),tenant,key==null?"list":key,plan.policy(),plan.directory(),
                    local.size(),central.size(),both,(System.nanoTime()-start)/1000);
            }catch(RuntimeException unavailable){
                // 计划查询异常与身份复核失败分开处理，禁止记录 SDK 异常正文。
                result="unavailable";
            }finally{slots.release();}
        }
        if(result.equals("busy") || result.equals("unavailable"))
            LOG.warn("monitor-shadow route={} result={} request={} tenant={} micros={}",
                route,result,id,tenant,(System.nanoTime()-start)/1000);
        meters.timer("nexus.auth.monitor.shadow","route",route,"result",result)
            .record(System.nanoTime()-start,TimeUnit.NANOSECONDS);
    }
}
