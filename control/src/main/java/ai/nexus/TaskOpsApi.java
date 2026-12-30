package ai.nexus;

import java.security.Principal;
import org.springframework.http.*;
import org.springframework.web.bind.annotation.*;
import static ai.nexus.AccessChecks.require;

/** 按运维授权窗口提供工单请求诊断，响应不携带请求标识、原文和费用。 */
@RestController
public class TaskOpsApi {
    private final AuthorizationService auth;
    private final OpsMapper data;

    TaskOpsApi(AuthorizationService auth,OpsMapper data) {
        this.auth=auth;
        this.data=data;
    }

    /** 原项目监控权限和应用实例范围都通过后才披露整窗统计。 */
    @GetMapping("/admin/v1/projects/{p}/ops/task-diagnostics")
    public ResponseEntity<OpsMapper.TaskMetrics> explain(Principal user,@PathVariable int p,
            @RequestParam String app,@RequestParam String node,@RequestParam long start,@RequestParam long end) {
        auth.monitor(user,p,"task-diagnostics");
        require(app.matches("[a-zA-Z0-9_.:-]{1,128}") && node.matches("[a-zA-Z0-9_.:-]{1,128}")
                && start>=0 && end>start && end-start<=86400 && end<=253402300799L,HttpStatus.BAD_REQUEST);
        var metrics=data.taskMetrics(p,user.getName(),app,node,start,end);
        require(metrics!=null,HttpStatus.FORBIDDEN);
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(metrics);
    }
}
