package ai.nexus;

import java.security.Principal;
import java.util.*;
import org.springframework.web.bind.annotation.*;

/** 影响评审与发布分开，登录主体由控制面提供。 */
@RestController
@RequestMapping("/admin/v1/projects/{p}/impacts/{trial}")
public class ImpactApi {
    private final ImpactService service;
    ImpactApi(ImpactService service){this.service=service;}

    /** 读取待核对的范围、版本与摘要。 */
    @GetMapping
    public Map<String,Object> summary(Principal actor,@PathVariable int p,@PathVariable UUID trial){
        return service.summary(actor,p,trial);
    }

    /** 记录对同一摘要的明确同意或否决。 */
    @PostMapping(value="/review",headers="X-Nexus=console")
    public void review(Principal actor,@PathVariable int p,@PathVariable UUID trial,@RequestBody ImpactService.Vote vote){
        service.vote(actor,p,trial,vote);
    }
}
