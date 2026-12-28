package ai.nexus;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;

/** 模拟阻塞的治理客户端，验证并发上限、失败后的槽位释放和指标分组。 */
public final class MonitorShadowTest implements MonitorScope {
    private static final CountDownLatch started=new CountDownLatch(2),release=new CountDownLatch(1);
    private static final AtomicInteger calls=new AtomicInteger();
    private static final Set<String> requests=ConcurrentHashMap.newKeySet();

    /** 不访问网络，测试凭据只能来自调用线程的已验证身份。 */
    @Override public Plan read(String token,String member,String requestId){
        assert "fixture".equals(token) && "member".equals(member);
        assert requests.add(requestId);
        int index=calls.incrementAndGet();
        if(index<=2){
            started.countDown();
            try{if(!release.await(5,TimeUnit.SECONDS))throw new AssertionError("并发保护超时");}
            catch(InterruptedException failure){throw new AssertionError(failure);}
        }
        if(index==3)throw new IllegalStateException();
        return new Plan(requestId,1,1,Set.of("lab:3","other:5"));
    }

    private static void status(int expected,Runnable action){
        try{action.run();throw new AssertionError("未按预期拒绝");}
        catch(org.springframework.web.server.ResponseStatusException failure){
            assert failure.getStatusCode().value()==expected;
        }
    }

    /** 回环桩仅记录次数，确认拒绝不重试、瞬断可恢复、持续失败有界。 */
    private static void verifyContextRetry() throws Exception {
        var server=com.sun.net.httpserver.HttpServer.create(new java.net.InetSocketAddress("127.0.0.1",0),0);
        var calls=new java.util.concurrent.atomic.AtomicInteger();
        server.createContext("/",exchange->{
            int count=calls.incrementAndGet();
            int code=Integer.parseInt(exchange.getRequestURI().getPath().substring(1));
            exchange.sendResponseHeaders(code==502 && count==2?200:code,-1);
            exchange.close();
        });
        server.start();
        try(var client=java.net.http.HttpClient.newBuilder().proxy(java.net.http.HttpClient.Builder.NO_PROXY).build()){
            for(int status:new int[]{401,403,429,502,503}){
                calls.set(0);
                var url=java.net.URI.create("http://127.0.0.1:"+server.getAddress().getPort()+"/"+status);
                var req=java.net.http.HttpRequest.newBuilder(url).timeout(java.time.Duration.ofSeconds(3))
                        .POST(java.net.http.HttpRequest.BodyPublishers.ofString("{}")).build();
                assert AuthPlatform.context(client,req).statusCode()==(status==502?200:status);
                assert calls.get()==(status>=500?2:1);
            }
        }finally{server.stop(0);}
    }

    public static void main(String[] args) throws Exception {
        var registry=new SimpleMeterRegistry();
        assert AuthFailure.classify(new ExecutionException(new java.net.ConnectException()))==AuthFailure.CONNECTION;
        assert AuthFailure.classify(new java.net.http.HttpTimeoutException("private"))==AuthFailure.TIMEOUT;
        assert AuthFailure.classify(AuthFailure.RESPONSE.mark(new IllegalStateException()))==AuthFailure.RESPONSE;
        assert AuthFailure.classify(new RuntimeException())==AuthFailure.DEPENDENCY;
        if(AuthPlatform.local()){
            // 默认登录只公开公共客户端数据，后端禁止旧密码与租户账号绕过 Casdoor。
            var enterprise=new Enterprise(registry,io.micrometer.observation.ObservationRegistry.NOOP);
            assert enterprise.config().equals(Map.of("enabled",true,"primary","casdoor","client","nexus-console",
                    "scope","openid","issuer","http://127.0.0.1:18190"));
            // 同名账号、错误代际、冲突绑定和未配置管理员时都不能进入平台管理。
            String subject="00000000-0000-0000-0000-000000000002";
            String member="00000000-0000-0000-0000-000000000003:00000000-0000-0000-0000-000000000004:1";
            assert Enterprise.resolve("nexus-admin",member,null)==null;
            assert Enterprise.resolve("other",member,"admin")==null;
            assert "nexus-viewer".equals(Enterprise.resolve("other",member,"nexus-viewer"));
            assert Enterprise.resolve(subject,null,null)==null;
            assert Enterprise.resolve(subject,member.replaceFirst(":1$",":2"),null)==null;
            assert Enterprise.resolve(subject,member.replace("003:","005:"),null)==null;
            if(System.getenv("NEXUS_AUTH_LOCAL_ADMIN")!=null){
                verifyContextRetry();
                assert Enterprise.reserved(subject);
                assert Enterprise.resolve(subject,member,"ordinary")==null;
                assert ("@"+subject).equals(Enterprise.resolve(subject,member,null));
                assert Enterprise.isPlatform("@"+subject);
                assert !Enterprise.isPlatform("@not-bound");
                assert Enterprise.resolve("other",member,"@"+subject)==null;
                String second=subject.replaceFirst("002$","005");
                assert ("@"+second).equals(Enterprise.resolve(second,member.replace("003:","006:").replace("004:","007:"),null));
                assert Enterprise.resolve(second,member,null)==null;
                assert "ROLE_ADMIN".equals(Enterprise.authorities("admin").getFirst().getAuthority());
            }else assert Enterprise.resolve(subject,member,null)==null;
            var users=new Control().users(null);
            assert users.loadUserByUsername("admin").getUsername().equals("admin");
            for(String name:List.of("team","viewer","finance","member")){
                try{users.loadUserByUsername(name);throw new AssertionError("本地账号绕过统一登录");}
                catch(org.springframework.security.core.userdetails.UsernameNotFoundException expected){}
            }
            try{
                var daily=new MonitorShadow(enterprise,registry);
                assert args.length==0 && daily.enforced("nexus-sso") && !daily.enforced("other");
            }catch(IllegalStateException invalid){assert args.length==1;}
            System.out.println("PASS local Casdoor, emergency admin and required scope");
            return;
        }
        var observations=io.micrometer.observation.ObservationRegistry.create();
        observations.observationConfig().observationHandler(
                new io.micrometer.core.instrument.observation.DefaultMeterObservationHandler(registry));
        var shadow=new MonitorShadow(new Enterprise(registry,observations),registry);
        var auth=UsernamePasswordAuthenticationToken.authenticated("user",null,List.of());
        Map<String,Object> lab=Map.of("tenant","lab","id",3,"role","VIEWER");
        Runnable check=()->shadow.detail(auth,3,lab,true,"overview");
        boolean strict=args.length>0;
        if(strict)status(403,check);else check.run();
        shadow.attach(auth,"fixture","member");
        shadow.detail(auth,3,Map.of("tenant","other"),true,"overview");
        assert calls.get()==0;
        try(var pool=Executors.newFixedThreadPool(2)){
            var first=pool.submit(check);
            var second=pool.submit(check);
            try{
                assert started.await(5,TimeUnit.SECONDS);
                if(strict)status(503,check);else check.run();
                assert calls.get()==2;
            }finally{release.countDown();}
            first.get();
            second.get();
        }
        if(strict){
            status(503,check);
            check.run();
            status(403,()->shadow.detail(auth,4,lab,true,"overview"));
            Map<String,Object> viewer=Map.of("tenant","lab","id",4,"role","VIEWER");
            Map<String,Object> multi=Map.of("tenant","lab","id",5,"role","OPERATOR");
            var filtered=shadow.list(auth,List.of(lab,viewer,multi),"tenancy");
            assert filtered.size()==2 && filtered.contains(lab);
            assert filtered.getLast().get("permissions").equals(List.of("KEYS","WORKSPACE"));
            assert !multi.containsKey("permissions");
            // 使用相同的中央结果复核三个对外入口，禁止旧版工作区把纯监控项目重新带回。
            Map<String,Object> custom=Map.of("tenant","lab","id",6,"role","C_OPS","actions","MONITOR,BILLING");
            var local=List.of(lab,viewer,multi,custom);
            var service=new AuthorizationService(null,shadow);
            List<Map<String,Object>> first=null;
            for(var view:AuthorizationService.ProjectView.values()){
                var scopes=service.effectiveProjects(auth,local,view);
                if(first==null)first=scopes;
                assert first.equals(scopes);
                assert scopes.stream().map(row->row.get("id")).toList().equals(List.of(3,5,6));
                assert scopes.getLast().get("actions").equals("BILLING");
                assert scopes.getLast().get("permissions").equals(List.of("BILLING"));
            }
            var basic=UsernamePasswordAuthenticationToken.authenticated("admin",null,List.of());
            assert service.effectiveProjects(basic,List.of(viewer),AuthorizationService.ProjectView.WORKSPACE).isEmpty();
            assert AuthorizationService.Action.KEY_ISSUE.allowed(Set.of("KEYS"));
            assert !AuthorizationService.Action.KEY_ISSUE.allowed(Set.of("KEY_ROTATE"));
            assert !AuthorizationService.Action.MODEL_CREATE.allowed(Set.of("KEYS"));
            System.out.println("PASS enforced MONITOR busy, unavailable, recovery, denied and mixed-role list");
            return;
        }
        check.run();
        shadow.detail(auth,3,lab,false,"overview");
        shadow.detail(auth,4,lab,true,"overview");
        shadow.list(auth,List.of(lab),"tenancy");
        shadow.list(auth,List.of(Map.of("tenant","lab","id",4,"role","VIEWER")),"tenancy");
        assert calls.get()==7;
        assert observations.getCurrentObservation()==null;
        assert registry.get("nexus.auth.scope").tag("outcome","capacity").timer().count()==1;
        assert registry.get("nexus.auth.scope").tag("outcome","match").timer().count()==3;
        for(String result:List.of("busy","unavailable","local_only","central_only","mixed"))
            assert registry.get("nexus.auth.monitor.shadow").tag("result",result).timer().count()==1;
        assert registry.get("nexus.auth.monitor.shadow").tags("route","overview","result","match").timer().count()==2;
        assert registry.get("nexus.auth.monitor.shadow").tags("route","tenancy","result","match").timer().count()==1;
        System.out.println("PASS monitor shadow isolation, bounded concurrency, recovery and directional differences");
    }
}
