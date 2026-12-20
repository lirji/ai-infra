package ai.nexus;

import java.util.*;
import java.security.Principal;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import static ai.nexus.AccessChecks.require;

/** 统一查询管理员可见的监控规则，供告警视图和事件复核使用。 */
@Service
public class AlertService {
    private final AuthorizationService authorization;
    private final org.springframework.web.client.RestClient prometheus;

    AlertService(AuthorizationService authorization,org.springframework.web.client.RestClient.Builder builder){
        this.authorization=authorization;
        var factory=new org.springframework.http.client.SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(300);
        factory.setReadTimeout(750);
        prometheus=builder.clone().baseUrl("http://127.0.0.1:19105").requestFactory(factory).build();
    }

    List<Map<String,String>> alerts(Principal user,int p,boolean runtime){
        authorization.access(user,p);
        AccessChecks.require(Enterprise.isPlatform(user.getName()),HttpStatus.FORBIDDEN);
        try {
            var response=prometheus.get().uri("/api/v1/rules").retrieve().body(com.fasterxml.jackson.databind.JsonNode.class);
            AccessChecks.require(response!=null && response.path("status").asText().equals("success"),HttpStatus.SERVICE_UNAVAILABLE);
            var rules=new ArrayList<Map<String,String>>();
            for(var group:response.at("/data/groups")){
                String name=group.path("name").asText();
                if(!name.equals("nexus-gateway")&&!(runtime&&name.equals("nexus-runtime")))continue;
                for(var rule:group.path("rules")){
                    if(!"alerting".equals(rule.path("type").asText()))continue;
                    rules.add(Map.of("group",name,"severity",rule.at("/labels/severity").asText(),
                        "instances",Integer.toString(rule.path("alerts").size()),"name",rule.path("name").asText(),"state",rule.path("state").asText(),
                        "health",rule.path("health").asText(),"summary",rule.at("/annotations/summary").asText()));
                }
            }
            AccessChecks.require(!rules.isEmpty(),HttpStatus.SERVICE_UNAVAILABLE);
            return rules;
        } catch(org.springframework.web.client.RestClientException e){
            throw new org.springframework.web.server.ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE);
        }
    }
}
