package ai.nexus;

import com.lrj.authz.sdk.CentralAccessClient;
import com.lrj.authz.protocol.CentralAccessDtos.Check;
import com.lrj.authz.protocol.ScopeDtos;
import java.time.Duration;
import java.util.*;

/** 固定回环服务及应用分区，只接受 SDK 验证后的指定项目规则。 */
public final class PlatformMonitorScope implements MonitorScope {
    private final CentralAccessClient sdk=new CentralAccessClient(AuthPlatform.BASE,
        System.getenv("NEXUS_AUTH_SERVICE_TOKEN"),"ai-infra",AuthPlatform.ENVIRONMENT,Duration.ofMillis(300),Duration.ofMillis(1500));

    /** 区分空授权和依赖异常，复核计划主体与本次身份解析结果一致。 */
    @Override public Plan read(String token,String member,String requestId){
        var check=new Check(UUID.fromString(System.getenv("NEXUS_AUTH_TENANT")).toString(),
            Long.parseLong(member.substring(member.lastIndexOf(':')+1)),requestId,
            "ai-infra.project.monitor",ScopeDtos.AI_INFRA_PROJECT_RESOURCE_TYPE);
        var plan=sdk.scopePlan(token,check);
        var c=plan.context();
        if(!member.equals(c.principalId()+":"+c.membershipId()+":"+c.membershipGeneration())
                || !"ai-infra-control".equals(c.callerServiceId()))throw AuthFailure.RESPONSE.mark(new IllegalStateException());
        Set<String> projects=new HashSet<>();
        // 单项授权限一种条件，不同授权按并集合并。新增规则类型需要显式适配。
        for(var option:plan.alternatives()){
            if(option.clauses().size()!=1 || option.clauses().getFirst().kind()!=ScopeDtos.Kind.SPECIFIED_RESOURCES)
                throw AuthFailure.RESPONSE.mark(new IllegalStateException());
            projects.addAll(option.clauses().getFirst().values());
        }
        return new Plan(plan.decisionId(),plan.policyEpoch(),plan.directoryEpoch(),Set.copyOf(projects));
    }
}
