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

    private JsonNode read(Principal user,int p,String app,String task,String state,String id,String run,UUID cursor,int limit,boolean detail,Long from,Long to) throws Exception {
        auth.access(user,p);
        require(app.matches("[a-zA-Z0-9_.:-]{1,128}") && limit>0 && limit<=50
                && (task==null || task.matches("[a-zA-Z0-9_.:-]{1,128}"))
                && (state==null || state.matches("OPEN|TRANSFERRED|SOLVED|UNSOLVED|REOPENED|UNKNOWN")),HttpStatus.BAD_REQUEST);
        require(run==null || run.matches("[a-zA-Z0-9_.:-]{1,128}"),HttpStatus.BAD_REQUEST);
        require((from==null || from>=0) && (to==null || to>0) &&
                (from==null || to==null || from<to),HttpStatus.BAD_REQUEST);
        var page=new TaskValueMapper.Page(p,user.getName(),app,task,state,id,run,
                cursor==null?null:cursor.toString(),limit,from,to);
        String result;
        if (detail) result=mapper.tasks(p,user.getName(),app,task,state,id,limit);
        else if (id==null) result=mapper.taskPage(page);
        else result=mapper.stepPage(page);
        require(result!=null,HttpStatus.FORBIDDEN);
        require(!result.equals("missing"),HttpStatus.NOT_FOUND);
        require(!result.isEmpty(),HttpStatus.CONFLICT);
        // 旧详情过大时只返回状态码，客户端改用步骤分页，禁止静默截断。
        require(result.getBytes(java.nio.charset.StandardCharsets.UTF_8).length<=1048576,HttpStatus.valueOf(413));
        var data=json.readTree(result);
        if(detail)require(!data.path("items").path(0).path("steps").isNull(),HttpStatus.valueOf(413));
        return data;
    }

    /** 创建时间按 UTC 秒左闭右开过滤，续页须保留原始条件。 */
    @GetMapping
    public JsonNode list(Principal user,@PathVariable int p,@RequestParam String app,
                         @RequestParam(required=false) String taskRef,@RequestParam(required=false) String state,
                         @RequestParam(required=false) Long from,@RequestParam(required=false) Long to,
                         @RequestParam(required=false) UUID cursor,@RequestParam(defaultValue="20") int limit) throws Exception {
        return read(user,p,app,taskRef,state,null,null,cursor,limit,false,from,to);
    }

    /** 在同一冻结版本内逐页展开步骤，可限定运行。 */
    @GetMapping("/{id}/steps")
    public JsonNode steps(Principal user,@PathVariable int p,@PathVariable UUID id,@RequestParam String app,
            @RequestParam(required=false) String runRef,@RequestParam(required=false) UUID cursor,
            @RequestParam(defaultValue="20") int limit) throws Exception {
        return read(user,p,app,null,null,id.toString(),runRef,cursor,limit,false,null,null);
    }

    /** 返回同一导出修订内的工单状态与执行步骤。 */
    @GetMapping("/{id}")
    public JsonNode detail(Principal user,@PathVariable int p,@PathVariable UUID id,@RequestParam String app) throws Exception {
        var rows=read(user,p,app,null,null,id.toString(),null,null,1,true,null,null).path("items");
        require(!rows.isEmpty(),HttpStatus.NOT_FOUND);
        return rows.get(0);
    }
}
