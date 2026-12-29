package ai.nexus;

import java.security.Principal;
import org.springframework.http.*;
import org.springframework.web.bind.annotation.*;
import static ai.nexus.AccessChecks.require;

/** 只提供财务汇总，任务原文、用户引用和人工处理明细留在各自的受限来源。 */
@RestController
public class TaskValueApi {
    private final AuthorizationService auth;
    private final TaskValueMapper values;

    TaskValueApi(AuthorizationService auth, TaskValueMapper values) {
        this.auth=auth;
        this.values=values;
    }

    /** 不传版本时读取最新一次复核，最新 HOLD 不回落到历史结果。 */
    @GetMapping(value="/admin/v1/projects/{p}/ops/billing/task-costs/value",produces=MediaType.APPLICATION_JSON_VALUE)
    public ResponseEntity<String> value(Principal user, @PathVariable int p, @RequestParam String app,
            @RequestParam long start, @RequestParam long end, @RequestParam String basis,
            @RequestParam(required=false) String version) {
        auth.permit(user,p,AuthorizationService.Action.BILLING,false);
        require(app.matches("[a-zA-Z0-9_.:-]{1,128}") && start>=0 && end>start && end-start<=31L*86400
                && "confirmed".equals(basis) && (version==null || version.matches("[a-f0-9]{64}")),HttpStatus.BAD_REQUEST);
        String value=values.readValue(p,user.getName(),app,start,end,version);
        require(value!=null,HttpStatus.FORBIDDEN);
        require(!value.isEmpty(),HttpStatus.NOT_FOUND);
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(value);
    }
}
