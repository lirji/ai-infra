package ai.nexus;

import com.lrj.authz.core.SpiceDbProjectionGraph;
import com.lrj.authz.governance.access.domain.AccessModels.*;
import com.lrj.authz.governance.catalog.domain.CatalogModels.*;
import com.lrj.authz.governance.identity.application.BootstrapCommand;
import com.lrj.authz.governance.identity.authentication.VerifiedLogin;
import com.lrj.authz.governance.projection.domain.ProjectionModels;
import com.lrj.authz.governance.runtime.configuration.GovernanceConfigurationFile;
import com.lrj.authz.governance.runtime.persistence.*;
import com.lrj.authz.governance.shared.application.AccessValues;
import com.lrj.authz.protocol.CentralAccessDtos.Check;
import com.lrj.authz.protocol.ScopeDtos.*;
import com.lrj.authz.sdk.CentralAccessClient;
import java.time.*;
import java.util.*;

/** 一次性隔离库验收。只用治理用例发布、授权和撤销，判定通过真实服务及 SDK 获取。 */
public final class ProjectScopeProbe {
    private static final String APP="ai-infra", ENV="isolated", CAP=APP+".project.monitor", TYPE="ai_infra_project";
    private static String id(){return UUID.randomUUID().toString();}

    /** 必须等策略与目录都可读才核对最终决定。 */
    private static void project(GovernanceRuntime runtime, SpiceDbProjectionGraph graph, Partition p){
        for(var kind:List.of(ProjectionModels.Kind.POLICY,ProjectionModels.Kind.DIRECTORY))
            if(runtime.reliableProjector(graph).step(p,kind,id())!=ProjectionModels.Step.READY)
                throw new AssertionError("投影未就绪");
    }

    private static Check check(String tenant){
        return new Check(tenant,1L,id(),CAP,TYPE);
    }

    /** HTTP 请求和项目事实分别绑定中央租户、Ai-Infra 本地租户和项目编号。 */
    private static boolean allowed(CentralAccessClient client,String user,String tenant,String resource){
        var facts=new Facts(tenant,TYPE,resource,1,null,null,List.of(),null,null);
        return "ALLOW".equals(client.checkResource(user,check(tenant),facts).decision());
    }

    public static void main(String[] args) throws java.io.IOException {
        String tenant=System.getenv("PILOT_TENANT"), subject=System.getenv("PILOT_OWNER");
        String user=System.getenv("PILOT_USER"), key="lab:"+Integer.parseInt(args[1]);
        String issuer="http://localhost:18090";
        var config=GovernanceConfigurationFile.read(args[0]);
        var db=GovernanceDatabase.from(config);
        if(!db.jdbcUrl().matches("jdbc:postgresql://127[.]0[.]0[.]1:[0-9]+/auth_gov_p1_test_[a-f0-9]{12}"))
            throw new IllegalArgumentException("只接受专用验收库");
        var graph=new SpiceDbProjectionGraph(config.getProperty("scope.graph.http"),
                config.getProperty("scope.graph.key"),Duration.ofSeconds(3));
        var sdk=new CentralAccessClient("http://127.0.0.1:18091",System.getenv("PILOT_SERVICE"),
                APP,ENV,Duration.ofSeconds(1),Duration.ofSeconds(6));
        try(var runtime=GovernanceRuntime.open(db,false)){
            var owner=new BootstrapCommand(id(),"scope-test",tenant,"nexus-"+tenant,id(),issuer,subject,id(),
                    Instant.parse("2020-01-01T00:00:00Z"),null,"ai-infra",tenant,"owner");
            runtime.identity().bootstrapEmployee(owner);
            var login=new VerifiedLogin(issuer,subject);
            runtime.catalog().register(APP,owner.principalId(),"http://127.0.0.1:19258","scope-test",id());
            runtime.catalog().publish(login,new Manifest("1",APP,1,
                    List.of(new Capability(CAP,TYPE,Risk.NORMAL)),List.of()),id());
            var p=new Partition(tenant,APP,ENV);
            // 长稳窗口仅调整本次专用库中单个只读项目的有效时间。
            boolean observe="86400".equals(System.getenv("NEXUS_OBSERVE_SECONDS"));
            runtime.access().bootstrap(p,new Delegation(owner.membershipId(),1,
                    AccessValues.json(List.of(CAP)),observe?90000:3600),"scope-test",id());
            var role=runtime.access().createRole(login,p,id(),"monitor",1,List.of(CAP));
            runtime.access().enableStrict(login,p,id());
            var rule=new Rule(1,TYPE,List.of(new Clause(Kind.SPECIFIED_RESOURCES,List.of(key),false)));
            var grant=runtime.access().grantScoped(login,p,id(),System.getenv("PILOT_MEMBER"),1,
                    role.id(),rule,id(),Instant.now(),Instant.now().plusSeconds(observe?88200:600));
            project(runtime,graph,p);
            var plan=sdk.requireScope(user,check(tenant));
            if(plan.alternatives().size()!=1 || !plan.alternatives().getFirst().clauses().equals(rule.clauses())
                    || !allowed(sdk,user,tenant,key) || allowed(sdk,user,tenant,"other:"+args[1])
                    || allowed(sdk,user,tenant,"lab:"+(Integer.parseInt(args[1])+1)))
                throw new AssertionError("中央项目集合不匹配");
            // 父进程在授权有效期内发起真实控制面请求，完成后才撤权。
            java.nio.file.Files.createFile(java.nio.file.Path.of(args[2]));
            if(System.in.read()!=1)throw new AssertionError("控制面对照未完成");
            runtime.access().revoke(login,p,id(),grant.id(),1);
            project(runtime,graph,p);
            // 长稳结束时首个令牌已经过期，由父进程持新令牌核对撤权判定。
            if(!observe && allowed(sdk,user,tenant,key))throw new AssertionError("撤权后旧令牌仍有项目权限");
            System.out.println("PASS central project scope, tenant boundary and revocation");
        }
    }
}
