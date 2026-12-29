package ai.nexus;

import java.security.Principal;
import java.util.UUID;
import com.fasterxml.jackson.databind.*;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;
import static ai.nexus.AccessChecks.require;

/** 工单查询按项目和应用二次收窄，详情不包含账单或原文。 */
@RestController
@RequestMapping("/admin/v1/projects/{p}/tasks")
public class TaskTimelineApi {
    private final AuthorizationService auth;
    private final TaskValueMapper mapper;
    private final ObjectMapper json;

    TaskTimelineApi(AuthorizationService auth, TaskValueMapper mapper, ObjectMapper json) {
        this.auth=auth;
        this.mapper=mapper;
        this.json=json;
    }

    private JsonNode read(Principal user,int p,String app,String task,String state,String id,int limit) throws Exception {
        auth.access(user,p);
        require(app.matches("[a-zA-Z0-9_.:-]{1,128}") && limit>0 && limit<=50
                && (task==null || task.matches("[a-zA-Z0-9_.:-]{1,128}"))
                && (state==null || state.matches("OPEN|TRANSFERRED|SOLVED|UNSOLVED|REOPENED|UNKNOWN")),HttpStatus.BAD_REQUEST);
        var result=mapper.tasks(p,user.getName(),app,task,state,id,limit);
        require(result!=null,HttpStatus.FORBIDDEN);
        return json.readTree(result);
    }

    /** 最近工单列表。可按脱敏工单号定位更早的记录。 */
    @GetMapping
    public JsonNode list(Principal user,@PathVariable int p,@RequestParam String app,
                         @RequestParam(required=false) String taskRef,@RequestParam(required=false) String state,
                         @RequestParam(defaultValue="20") int limit) throws Exception {
        return read(user,p,app,taskRef,state,null,limit);
    }

    /** 返回同一导出修订内的工单状态与执行步骤。 */
    @GetMapping("/{id}")
    public JsonNode detail(Principal user,@PathVariable int p,@PathVariable UUID id,@RequestParam String app) throws Exception {
        var rows=read(user,p,app,null,null,id.toString(),1).path("items");
        require(!rows.isEmpty(),HttpStatus.NOT_FOUND);
        return rows.get(0);
    }
}
