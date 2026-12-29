package ai.nexus;

import java.security.Principal;
import java.util.*;
import org.springframework.http.*;
import org.springframework.web.bind.annotation.*;
import ai.nexus.FailureReviewService.*;

/** 受限整改队列，写入仅回传整改编号。 */
@RestController
@RequestMapping(value="/admin/v1/projects/{p}/failures",produces=MediaType.APPLICATION_JSON_VALUE)
public class FailureApi {
    private final FailureReviewService service;
    FailureApi(FailureReviewService service){this.service=service;}

    /** 登记反馈、转接、重开、退化或工具异常。 */
    @PostMapping
    public Map<String,String> signal(Principal user,@PathVariable int p,@RequestHeader("Idempotency-Key") UUID key,
                                     @RequestBody Signal input){
        return Map.of("caseId",service.signal(user,p,key.toString(),input));
    }
    /** 分派或提交修复。 */
    @PostMapping("/{id}/review")
    public Map<String,String> review(Principal user,@PathVariable int p,@PathVariable UUID id,
            @RequestHeader("Idempotency-Key") UUID key,@RequestBody Decision input){
        return Map.of("caseId",service.decide(user,p,key.toString(),id.toString(),input,false));
    }
    /** 复验原题和邻题。 */
    @PostMapping("/{id}/verify")
    public Map<String,String> verify(Principal user,@PathVariable int p,@PathVariable UUID id,
            @RequestHeader("Idempotency-Key") UUID key,@RequestBody Decision input){
        return Map.of("caseId",service.decide(user,p,key.toString(),id.toString(),input,true));
    }
    /** 查看本应用队列，避免客户端缓存。 */
    @GetMapping
    public ResponseEntity<String> list(Principal user,@PathVariable int p,@RequestParam String app,
            @RequestParam(required=false) String state,@RequestParam(required=false) String topic,
            @RequestParam(required=false) UUID cursor){
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(service.list(user,p,app,state,topic,cursor));
    }
}
