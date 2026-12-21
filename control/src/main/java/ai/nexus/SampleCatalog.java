package ai.nexus;

import java.security.Principal;
import java.util.*;
import org.springframework.stereotype.Service;
import static org.springframework.http.HttpStatus.BAD_REQUEST;

/** 评测样本沿用零基序号，分页时无需传递题目、答案或评测数据。 */
@Service
class SampleCatalog {
    record Page(List<Map<String,Object>> rows,String next) {}
    private final AuthorizationService authorization;
    private final PlatformMapper mapper;

    SampleCatalog(AuthorizationService authorization,PlatformMapper mapper){
        this.authorization=authorization;
        this.mapper=mapper;
    }

    /** 连续翻页从序号继续，未携带游标时兼容原有跳页。 */
    Page page(Principal user,int p,UUID run,String category,int page,String cursor){
        authorization.access(user,p);
        AccessChecks.require(page>=1 && (cursor!=null||page<=100) && category.length()<=20,BAD_REQUEST);
        String scope="sample/"+p+"/"+run+"/"+category;
        int after=PageCursor.sample(cursor,scope);
        var rows=mapper.cases(p,run.toString(),category,cursor==null?(page-1)*20:0,after);
        String next=rows.size()>20?PageCursor.next(scope,rows.get(19).get("sample")):null;
        return new Page(rows.subList(0,Math.min(rows.size(),20)),next);
    }
}
