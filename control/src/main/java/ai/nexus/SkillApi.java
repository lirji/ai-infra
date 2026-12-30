package ai.nexus;

import java.security.Principal;
import java.util.*;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.*;
import static ai.nexus.AccessChecks.require;
import static org.springframework.http.HttpStatus.*;

/** 提交受限导出引用，不接受脚本、原文、路径或模型凭证。 */
@RestController
@RequestMapping("/admin/v1/projects/{p}")
@Transactional(timeout=5)
public class SkillApi {
    private final SkillMapper db;
    private final AuthorizationService auth;
    SkillApi(SkillMapper db,AuthorizationService auth){this.db=db;this.auth=auth;}

    /** 目录、提交和读取分别重查项目归属及原工单授权。 */
    private String scope(Principal actor,int p){
        auth.permit(actor,p,AuthorizationService.Action.WORKSPACE,true);
        require(db.lockProject(p)!=null,FORBIDDEN);
        return actor.getName();
    }

    /** 查询本人当前工单可用的具体版本。 */
    @GetMapping("/skills")
    public List<Map<String,Object>> catalog(Principal actor,@PathVariable int p,@RequestParam String app,@RequestParam UUID taskId){
        return db.catalog(p,scope(actor,p),app,taskId.toString());
    }

    /** 有界入队，原号仅允许完全一致的重投。 */
    @PostMapping(value="/skill-runs",headers="X-Nexus=console")
    @ResponseStatus(ACCEPTED)
    public Map<String,String> submit(Principal actor,@PathVariable int p,@RequestHeader("Idempotency-Key") UUID key,
                                     @RequestBody SkillMapper.Target target){
        require(target.binding()!=null && target.taskId()!=null && target.revision()>0,BAD_REQUEST);
        String id=db.submit(p,scope(actor,p),key.toString(),target);
        require(id!=null,CONFLICT);
        return Map.of("runId",id);
    }

    /** 只返回原使用者仍有权读取的脱敏汇总。 */
    @GetMapping("/skill-runs/{id}")
    public Map<String,Object> result(Principal actor,@PathVariable int p,@PathVariable UUID id){
        var row=db.result(p,scope(actor,p),id.toString());
        require(row!=null,NOT_FOUND);
        return row;
    }
}
