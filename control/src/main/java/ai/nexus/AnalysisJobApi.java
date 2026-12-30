package ai.nexus;

import java.security.Principal;
import java.util.Map;
import java.util.UUID;
import org.springframework.http.*;
import org.springframework.web.bind.annotation.*;
import static ai.nexus.AccessChecks.require;

/** 仅受理已导入的单个工单修订。执行由当前用户显式触发，不开放脚本或模型入口。 */
@RestController
@RequestMapping(value="/admin/v1/projects/{p}/analysis-jobs",produces=MediaType.APPLICATION_JSON_VALUE)
public class AnalysisJobApi {
    private final AnalysisJobService service;
    AnalysisJobApi(AnalysisJobService service){this.service=service;}
    record Target(String app,UUID taskId,long targetRevision,Long expectedRevision){}
    record Action(String app,long expectedRevision){}

    /** 新建时预期版本必须为零，重投返回同一作业编号。 */
    @PostMapping
    @ResponseStatus(HttpStatus.ACCEPTED)
    public Map<String,String> submit(Principal user,@PathVariable int p,@RequestHeader("Idempotency-Key") UUID key,
                                     @RequestBody Target input){
        require(input.expectedRevision()!=null && input.expectedRevision()==0 && input.taskId()!=null
                && input.targetRevision()>0,HttpStatus.BAD_REQUEST);
        return Map.of("jobId",service.submit(user,p,input.app(),key.toString(),input.taskId().toString(),input.targetRevision()));
    }

    /** 读取原任务版本的脱敏统计。 */
    @GetMapping("/{id}")
    public ResponseEntity<String> read(Principal user,@PathVariable int p,@PathVariable UUID id,@RequestParam String app){
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(service.read(user,p,app,id.toString()));
    }

    /** 执行键固定为作业号。回执未知时按作业号查证，重复领取不会产生第二份结果。 */
    @PostMapping("/{id}/run")
    public ResponseEntity<String> execute(Principal user,@PathVariable int p,@PathVariable UUID id,
            @RequestHeader("Idempotency-Key") UUID key,@RequestBody Action input){
        require(key.equals(id) && input.expectedRevision()>0,HttpStatus.BAD_REQUEST);
        Long epoch=service.claim(user,p,input.app(),id.toString(),input.expectedRevision());
        if(epoch!=null){
            require(epoch>0,HttpStatus.CONFLICT);
            service.finish(user,p,input.app(),id.toString(),epoch);
        }
        return read(user,p,id,input.app());
    }

    /** 取消尚未完成的计算，不删除事件回执。 */
    @PostMapping("/{id}/cancel")
    public ResponseEntity<String> cancel(Principal user,@PathVariable int p,@PathVariable UUID id,
            @RequestHeader("Idempotency-Key") UUID key,@RequestBody Action input){
        require(input.expectedRevision()>0,HttpStatus.BAD_REQUEST);
        service.cancel(user,p,input.app(),id.toString(),key.toString(),input.expectedRevision());
        return read(user,p,id,input.app());
    }
}
