package ai.nexus;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.HashSet;
import java.util.Set;
import org.springframework.beans.factory.SmartInitializingSingleton;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping;

/** 在 Web 服务启动前双向核对实际控制器与独立维护的入口清单，原有权限检查仍在业务层执行。 */
@Component
@ConditionalOnWebApplication(type=ConditionalOnWebApplication.Type.SERVLET)
final class RoutePolicy implements SmartInitializingSingleton {
    private final RequestMappingHandlerMapping routes;

    RoutePolicy(@Qualifier("requestMappingHandlerMapping") RequestMappingHandlerMapping routes) {
        this.routes=routes;
    }

    /** 路由别名必须逐项登记，拒绝未限定 HTTP 方法、重复路径或失效登记。 */
    @Override
    public void afterSingletonsInstantiated() {
        Set<String> expected=new HashSet<>();
        try {
            var policy=new ClassPathResource("route-policy.txt").getContentAsString(StandardCharsets.UTF_8);
            policy.lines().forEach(key -> {
                if(!expected.add(key)) throw new IllegalStateException("Duplicate route policy "+key);
            });
        } catch(IOException e) {
            throw new IllegalStateException("Route policy unavailable",e);
        }
        routes.getHandlerMethods().forEach((info,handler) -> {
            var type=handler.getBeanType();
            if(!type.getPackageName().startsWith("ai.nexus")) return;
            var verbs=info.getMethodsCondition().getMethods();
            if(verbs.isEmpty()) throw new IllegalStateException("Unbounded method "+info);
            for(var verb:verbs) for(var path:info.getPatternValues()) {
                String key=type.getSimpleName()+" "+verb+" "+path;
                if(!expected.remove(key)) throw new IllegalStateException("Unclassified route "+key);
            }
        });
        if(!expected.isEmpty()) throw new IllegalStateException("Unused route policies "+expected);
    }
}
