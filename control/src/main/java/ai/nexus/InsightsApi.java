package ai.nexus;

import com.fasterxml.jackson.databind.JsonNode;
import java.security.Principal;
import java.time.*;
import java.util.*;
import java.util.concurrent.Semaphore;
import org.springframework.http.HttpStatus;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.transaction.annotation.*;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.client.RestClient;

/** 项目级运营分析和可重复的本地格式评测。浏览器不接触供应商凭据。 */
@RestController
public class InsightsApi {
    private final com.fasterxml.jackson.databind.ObjectMapper json=new com.fasterxml.jackson.databind.ObjectMapper();
    private final Api api;
    private final InsightsMapper data;
    private final FleetMapper fleet;
    private final RestClient mock;
    private final RestClient prometheus;
    private final TransactionTemplate tx;
    private final Semaphore slot=new Semaphore(1);

    public InsightsApi(Api api,InsightsMapper data,FleetMapper fleet,RestClient.Builder builder,TransactionTemplate tx){
        this.api=api;
        this.data=data;
        this.fleet=fleet;
        this.tx=tx;
        var factory=new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(300);
        factory.setReadTimeout(750);
        prometheus=builder.clone().baseUrl("http://127.0.0.1:19105").requestFactory(factory).build();
        mock=builder.baseUrl("http://127.0.0.1:19103").requestFactory(factory).build();
    }

    /** 同一读快照展示费用和预算。服务目标独立采用近二十四小时窗口。 */
    /** 只读账号仅查看汇总，不返回密钥、请求、账单和全局规则。 */
    @GetMapping("/admin/v1/projects/{p}/overview")
    public Map<String,Object> overview(Principal user,@PathVariable int p){
        api.permit(user,p,"MONITOR",false);
        return data.quality(p);
    }

    /** 财务按 UTC 日期核对生成费用，预留和实际估算分列。 */
    @GetMapping("/admin/v1/projects/{p}/ledger")
    public List<Map<String,Object>> ledger(Principal user,@PathVariable int p,@RequestParam LocalDate day){
        api.permit(user,p,"BILLING",false);
        return data.ledger(p,day);
    }

    @GetMapping("/admin/v1/projects/{p}/insights")
    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ)
    public Map<String,Object> insights(Principal user,@PathVariable int p,@RequestParam(defaultValue="7") int days){
        api.access(user,p);
        Api.require(days==7 || days==30,HttpStatus.BAD_REQUEST);
        return Map.of("admin","admin".equals(user.getName()),"quality",data.quality(p),"budget",fleet.settings(p),"costs",data.costs(p,days),
            "samples",data.samples(p),"today",LocalDate.now(ZoneOffset.UTC),"days",days);
    }

    /** 全局规则仅供管理员查看，不将 PromQL、主机标签和其它项目详情发给浏览器。 */
    @GetMapping("/admin/v1/projects/{p}/alerts")
    public List<Map<String,String>> alerts(Principal user,@PathVariable int p,
            @RequestParam(defaultValue="false") boolean runtime){
        api.access(user,p);
        Api.require("admin".equals(user.getName()),HttpStatus.FORBIDDEN);
        try {
            var response=prometheus.get().uri("/api/v1/rules").retrieve().body(JsonNode.class);
            Api.require(response!=null && response.path("status").asText().equals("success"),HttpStatus.SERVICE_UNAVAILABLE);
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
            Api.require(!rules.isEmpty(),HttpStatus.SERVICE_UNAVAILABLE);
            return rules;
        } catch(org.springframework.web.client.RestClientException e){
            throw new org.springframework.web.server.ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE);
        }
    }

    /** 分析只读已核对快照，按服务端工作区和项目逐行隔离，不占用账本事务。 */
    @GetMapping("/admin/v1/projects/{p}/analytics")
    public Map<String,Object> analytics(Principal user,@PathVariable int p){
        Api.require("admin".equals(user.getName()),HttpStatus.FORBIDDEN);
        api.access(user,p);
        String workspace=System.getenv("NEXUS_WORKSPACE");
        if(!"native".equals(workspace)&&!"docker".equals(workspace))return Map.of("available",false);
        var file=java.nio.file.Path.of("docker".equals(workspace)?"/analytics":".local/analytics/native","summary.json");
        try{
            if(!java.nio.file.Files.isRegularFile(file))return Map.of("available",false);
            Api.require(java.nio.file.Files.size(file)<4194304,HttpStatus.SERVICE_UNAVAILABLE);
            var report=json.readTree(file.toFile());
            var rows=new ArrayList<JsonNode>();
            for(var row:report.path("rows"))if(row.path("project").asInt(-1)==p)rows.add(row);
            return Map.of("available",true,"created",report.path("created").asText(),"rows",rows);
        }catch(java.io.IOException e){
            throw new org.springframework.web.server.ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE);
        }
    }

    private record Score(String code,String variant,boolean passed,long duration) {}

    /** 仅管理员可对固定模拟引擎发起两组受控请求。网络等待不占用数据库事务。 */
    @PostMapping(value="/admin/v1/projects/{p}/evaluate",headers="X-Nexus=console")
    public Map<String,String> evaluate(Principal user,@PathVariable int p){
        Api.require(!"1".equals(System.getenv("NEXUS_LIVE")),HttpStatus.FORBIDDEN);
        api.access(user,p);
        Api.require("admin".equals(user.getName()),HttpStatus.FORBIDDEN);
        Api.require(slot.tryAcquire(),HttpStatus.TOO_MANY_REQUESTS);
        try {
            var cases=data.cases();
            Api.require(cases.size()==3,HttpStatus.SERVICE_UNAVAILABLE);
            String run=UUID.randomUUID().toString();
            var scores=new ArrayList<Score>();
            for(int max:List.of(2,8)){
                for(var sample:cases){
                    String code=sample.get("code").toString();
                    String expected=sample.get("expected").toString();
                    long start=System.nanoTime();
                    // 模拟服务只接受明确长度的请求，防止流式写入绕过长度限制。
                    byte[] payload=json.valueToTree(Map.of("model","mock-chat","max_tokens",max,
                        "messages",List.of(Map.of("role","user","content",sample.get("prompt")))))
                        .toString().getBytes(java.nio.charset.StandardCharsets.UTF_8);
                    JsonNode response=mock.post().uri("/v1/chat/completions")
                        .contentType(org.springframework.http.MediaType.APPLICATION_JSON)
                        .contentLength(payload.length).body(payload).retrieve().body(JsonNode.class);
                    Api.require(response!=null && response.at("/choices/0/message/content").isTextual(),HttpStatus.BAD_GATEWAY);
                    String text=response.at("/choices/0/message/content").asText();
                    boolean passed=switch(code){
                        case "prefix" -> text.startsWith(expected);
                        case "ending" -> text.endsWith(expected);
                        case "contains" -> text.contains(expected);
                        default -> throw new IllegalStateException("未知评分项");
                    };
                    scores.add(new Score(code,"mock-chat / "+max,passed,(System.nanoTime()-start)/1_000_000));
                }
            }
            tx.executeWithoutResult(status->scores.forEach(s->data.save(p,run,s.code(),s.variant(),s.passed(),s.duration())));
            return Map.of("id",run);
        } catch(org.springframework.web.client.RestClientException e){
            throw new org.springframework.web.server.ResponseStatusException(HttpStatus.BAD_GATEWAY);
        } finally {
            slot.release();
        }
    }

    public record Comparison(UUID mini,UUID full,Boolean miniPass,Boolean fullPass){}

    /** 受信脚本仅报告精确匹配结果和请求编号，不能指定费用、模型、耗时或项目。 */
    @PostMapping("/internal/v1/comparison")
    @Transactional
    public void compare(@RequestHeader("X-Service") String token,@RequestBody Comparison c){
        Api.service(token);
        Api.require(c.mini()!=null && c.full()!=null && c.miniPass()!=null && c.fullPass()!=null,HttpStatus.BAD_REQUEST);
        String run=UUID.randomUUID().toString();
        Api.require(data.record(run,c.mini().toString(),"gpt-4.1-mini",c.miniPass())==1 &&
            data.record(run,c.full().toString(),"gpt-4.1",c.fullPass())==1,HttpStatus.CONFLICT);
    }

    /** 固定题库只下发问题，防止把答案拼进提示词。 */
    @GetMapping("/internal/v1/paper")
    public Map<String,String> paper(@RequestHeader("X-Service") String token){
        Api.service(token);
        return Map.of("prompt",data.paper().get("prompt"));
    }

    public record Sheet(UUID id,String answer,boolean stopped){}
    public record Pair(Sheet mini,Sheet full){}

    /** 两份答卷在同一事务中写入，错误模型、重复导入或跨项目请求均回滚。 */
    @PostMapping("/internal/v1/paper")
    @Transactional
    public void comparePaper(@RequestHeader("X-Service") String token,@RequestBody Pair pair){
        Api.service(token);
        String run=UUID.randomUUID().toString();
        String expected=data.paper().get("expected");
        grade(run,pair.mini(),"gpt-4.1-mini",expected);
        grade(run,pair.full(),"gpt-4.1",expected);
    }

    private void grade(String run,Sheet sheet,String model,String expected){
        Api.require(sheet!=null && sheet.id()!=null && sheet.answer()!=null && sheet.answer().length()<=512,HttpStatus.BAD_REQUEST);
        String answer=sheet.answer().strip();
        boolean valid=sheet.stopped() && answer.matches("[TF]{"+expected.length()+"}");
        var scores=json.createArrayNode();
        for(int i=0;i<expected.length();i++)scores.add(valid && answer.charAt(i)==expected.charAt(i));
        var detail=json.createObjectNode().put("valid",valid);
        detail.set("scores",scores);
        Api.require(data.grade(run,sheet.id().toString(),model,valid && answer.equals(expected),detail.toString())==1,HttpStatus.CONFLICT);
    }
}
