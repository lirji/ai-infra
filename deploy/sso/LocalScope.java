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
import com.lrj.authz.protocol.ScopeDtos.*;
import java.nio.file.*;
import java.time.*;
import java.util.*;

/** 在独立日常库按账号分别授予受控项目监控权限。应用所有者不参与控制台登录。 */
public final class LocalScope {
    private static final String APP="ai-infra", CAP=APP+".project.monitor", TYPE="ai_infra_project";
    private static final Path ROOT=Path.of(".local/nexus-sso");
    private static String id(){return UUID.randomUUID().toString();}
    private static String value(String name) throws Exception {return Files.readString(ROOT.resolve(name)).strip();}

    /** 两端共用同一份指定资源规则。编号不同则禁止把两个工作区的资源合并授权。 */
    public static void main(String[] args) throws Exception {
        var config=GovernanceConfigurationFile.read(ROOT.resolve("scope.properties").toString());
        var db=GovernanceDatabase.from(config);
        if(!db.jdbcUrl().equals("jdbc:postgresql://127.0.0.1:18192/governance"))
            throw new IllegalArgumentException("仅支持独立本机库");
        var graph=new SpiceDbProjectionGraph(config.getProperty("scope.graph.http"),
                config.getProperty("scope.graph.key"),Duration.ofSeconds(3));
        var tenant=value("tenant");
        var p=new Partition(tenant,APP,"local");
        String issuer="http://127.0.0.1:18190", subject=value("owner");
        var login=new VerifiedLogin(issuer,subject);
        try(var runtime=GovernanceRuntime.open(db,false)){
            if(!Files.exists(ROOT.resolve("grant"))){
                int project=Integer.parseInt(args[0]);
                if(project<=0 || !"init".equals(args[1]))throw new IllegalArgumentException("未指定初始化");
                var owner=new BootstrapCommand(id(),"nexus-local",tenant,"nexus-"+tenant,id(),issuer,subject,id(),
                        Instant.parse("2026-01-01T00:00:00Z"),null,"ai-infra",tenant,"owner");
                runtime.identity().bootstrapEmployee(owner);
                runtime.catalog().register(APP,owner.principalId(),"http://127.0.0.1:19104","nexus-local",id());
                runtime.catalog().publish(login,new Manifest("1",APP,1,
                        List.of(new Capability(CAP,TYPE,Risk.NORMAL)),List.of()),id());
                runtime.access().bootstrap(p,new Delegation(owner.membershipId(),1,
                        AccessValues.json(List.of(CAP)),31536000),"nexus-local",id());
                var role=runtime.access().createRole(login,p,id(),"monitor",1,List.of(CAP));
                runtime.access().enableStrict(login,p,id());
                var rule=new Rule(1,TYPE,List.of(new Clause(Kind.SPECIFIED_RESOURCES,
                        List.of("nexus-sso:"+project),false)));
                var now=Instant.now();
                var end=now.plus(Duration.ofDays(365));
                var grant=runtime.access().grantScoped(login,p,id(),value("member"),1,role.id(),rule,id(),now,end);
                Files.writeString(ROOT.resolve("grant"),grant.id()+"\n"+end,StandardOpenOption.CREATE_NEW);
            }
            // 平台管理员仍须取得中央监控授权。固定命令和起止时间，意外中断重试不延长授权。
            if("platform".equals(args[1]) && !Files.exists(ROOT.resolve("platform.grant"))){
                int project=Integer.parseInt(args[0]);
                if(project<=0)throw new IllegalArgumentException("无效项目");
                var role=runtime.access().state(login,p,null,null).roles().stream()
                    .filter(r->r.roleCode().equals("monitor") && r.version()==1
                            && r.capabilitiesJson().equals(AccessValues.json(List.of(CAP))))
                    .findFirst().orElseThrow();
                var rule=new Rule(1,TYPE,List.of(new Clause(Kind.SPECIFIED_RESOURCES,
                        List.of("nexus-sso:"+project),false)));
                var start=Instant.ofEpochSecond(Long.parseLong(value("platform.start")));
                var end=start.plus(Duration.ofDays(365));
                var grant=runtime.access().grantScoped(login,p,value("platform.grant-command"),
                    value("platform.member"),1,role.id(),rule,value("platform.grant-source"),start,end);
                Files.writeString(ROOT.resolve("platform.grant"),grant.id()+"\n"+end,StandardOpenOption.CREATE_NEW);
            }
            // 重跑只补投影，不重新开通、续期或覆盖人工撤销。
            for(var kind:List.of(ProjectionModels.Kind.POLICY,ProjectionModels.Kind.DIRECTORY))
                if(runtime.reliableProjector(graph).step(p,kind,id())!=ProjectionModels.Step.READY)
                    throw new IllegalStateException("权限投影未就绪");
        }
    }
}
