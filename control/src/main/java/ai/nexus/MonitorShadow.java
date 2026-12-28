package ai.nexus;

import java.security.Principal;
import java.util.*;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import io.micrometer.core.instrument.MeterRegistry;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.stereotype.Component;

/** 单租户 MONITOR 对照或双重授权。中央范围只能缩小本地授权，不跨请求保存。 */
@Component
final class MonitorShadow {
    private static final org.slf4j.Logger LOG=LoggerFactory.getLogger(MonitorShadow.class);
    private final String tenant;
    private final boolean enforce;
    private final MonitorScope sdk;
    private final MeterRegistry meters;
    private final io.micrometer.observation.ObservationRegistry observations;
    private final Semaphore waiting=new Semaphore(8);

    /** 本机多个标签页短时排队，队列满或超时仍拒绝，不复用旧授权结果。 */
    private boolean acquire(){
        if(slots.tryAcquire())return true;
        if(!AuthPlatform.local() || !waiting.tryAcquire())return false;
        try{return slots.tryAcquire(400,java.util.concurrent.TimeUnit.MILLISECONDS);}
        catch(InterruptedException interrupted){Thread.currentThread().interrupt();return false;}
        finally{waiting.release();}
    }

    private final Semaphore slots=new Semaphore(2);

    MonitorShadow(Enterprise enterprise,MeterRegistry meters){
        this.meters=meters;
        this.observations=enterprise.observations;
        String observe=System.getenv("NEXUS_AUTH_MONITOR_SHADOW");
        String strict=System.getenv("NEXUS_AUTH_MONITOR_ENFORCE");
        if(strict!=null && observe!=null)throw new IllegalStateException("监控对照和强制模式不能同时启用");
        enforce=strict!=null;
        tenant=enforce?strict:observe;
        // 本机已启用中央监控授权，配置缺失不能悄悄降级到本地判定。
        if(AuthPlatform.local() && !"nexus-sso".equals(strict))
            throw new IllegalStateException("日常身份服务必须启用指定租户的中央监控权限");
        if(tenant==null){sdk=null;return;}
        if(enterprise.vault==null || !tenant.matches("[a-z][a-z0-9-]{1,31}"))
            throw new IllegalStateException("监控对照要求隔离试点、会话复核和单个本地租户");
        sdk=ServiceLoader.load(MonitorScope.class).findFirst()
            .orElseThrow(()->new IllegalStateException("缺少监控对照 SDK"));
    }

    /** 返回租户实际生效的策略来源，供成员管理页解释授权边界。 */
    boolean enforced(String code){return enforce && code.equals(tenant);}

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
        Set<String> central=compare(user,route,allowed?Set.of(key):Set.of(),key);
        if(enforce && !central.contains(key))throw new ResponseStatusException(HttpStatus.FORBIDDEN);
    }

    /** 列表一次取完整计划，包含中央允许却未进入本地列表的项目。 */
    List<Map<String,Object>> list(Principal user,List<Map<String,Object>> scopes,String route){
        if(sdk==null)return scopes;
        Set<String> local=new HashSet<>();
        for(var scope:scopes)if(tenant.equals(scope.get("tenant")) && AuthorizationService.permissions(scope).contains("MONITOR"))
            local.add(tenant+":"+scope.get("id"));
        if(enforce && local.isEmpty())return scopes;
        Set<String> central=compare(user,route,local,null);
        if(!enforce)return scopes;
        // 只移除目标租户的监控能力，保留财务等独立动作。纯监控项目被拒绝后不能再出现在列表。
        var visible=new ArrayList<Map<String,Object>>();
        for(var scope:scopes){
            if(tenant.equals(scope.get("tenant")) && !central.contains(tenant+":"+scope.get("id"))){
                var actions=new HashSet<>(AuthorizationService.permissions(scope));
                if(actions.remove("MONITOR")){
                    if(actions.isEmpty())continue;
                    scope=new HashMap<>(scope);
                    var effective=actions.stream().sorted().toList();
                    scope.put("permissions",effective);
                    // 兼容仍读 actions 的客户端，避免降权后原始动作与最终列表互相矛盾。
                    if(scope.get("actions")!=null)scope.put("actions",String.join(",",effective));
                }
            }
            visible.add(scope);
        }
        return visible;
    }

    private Set<String> compare(Principal user,String route,Set<String> local,String key){
        Proof proof;
        if(user instanceof JwtAuthenticationToken jwt && jwt.getDetails() instanceof String member)
            proof=new Proof(jwt.getToken().getTokenValue(),member);
        else if(user instanceof Authentication auth && auth.getDetails() instanceof Proof known)proof=known;
        // Basic 及其衍生会话缺少中央身份证明，即使是本地管理员也不能直接访问试点监控。
        else return Set.of();
        // 项目判权与主体复核属于不同依赖调用，排队和 SDK 耗时都计入判权阶段。
        var span=io.micrometer.observation.Observation.createNotStarted("nexus.auth.scope",observations).start();
        try(var scope=span.openScope()){
            return decide(proof,route,local,key,span);
        }finally{span.stop();}
    }

    private Set<String> decide(Proof proof,String route,Set<String> local,String key,
                               io.micrometer.observation.Observation span){
        Set<String> decision=null;
        long start=System.nanoTime();
        String id=UUID.randomUUID().toString(),result="busy";
        AuthFailure reason=AuthFailure.CAPACITY;
        if(acquire()){
            try{
                var plan=sdk.read(proof.token,proof.member,id);
                Set<String> central=new HashSet<>();
                for(String resource:plan.projects())
                    if(key==null?resource.startsWith(tenant+":"):key.equals(resource))central.add(resource);
                decision=central;
                long both=local.stream().filter(central::contains).count();
                result=local.equals(central)?"match":both==local.size()?"central_only":
                    both==central.size()?"local_only":"mixed";
                LOG.info("monitor-shadow route={} result={} request={} decision={} tenant={} target={} policy={} directory={} local={} central={} both={} micros={}",
                    route,result,id,plan.decisionId(),tenant,key==null?"list":key,plan.policy(),plan.directory(),
                    local.size(),central.size(),both,(System.nanoTime()-start)/1000);
            }catch(RuntimeException unavailable){
                // 计划查询异常与身份复核失败分开处理，禁止记录 SDK 异常正文。
                decision=null;
                result="unavailable";
                reason=AuthFailure.classify(unavailable);
            }finally{slots.release();}
        }
        span.lowCardinalityKeyValue("outcome",decision==null?reason.code:result);
        if(decision==null){
            reason.record(meters,"scope");
            LOG.warn("monitor-shadow route={} result={} request={} tenant={} micros={} reason={}",
                route,result,id,tenant,(System.nanoTime()-start)/1000,reason.code);
        }
        meters.timer("nexus.auth.monitor.shadow","route",route,"result",result,"mode",enforce?"enforce":"shadow")
            .record(System.nanoTime()-start,TimeUnit.NANOSECONDS);
        if(enforce && decision==null)throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE);
        return decision==null?Set.of():decision;
    }
}
