package ai.nexus;

import java.security.Principal;
import java.util.*;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import static ai.nexus.AccessChecks.require;
import static org.springframework.http.HttpStatus.*;

/** 只处理受限信号与人工决定，不读取会话、原件、盲题和费用。 */
@Service
@Transactional(timeout=5)
public class FailureReviewService {
    record Scope(int project,String app,String actor,String tenant){}
    record Signal(String app,UUID taskId,String topic,String source,UUID eventId,int severity,
                  Map<String,Boolean> observed,String evidence){}
    record Decision(String app,long expectedRevision,String action,String cause,String owner,String fix,
                    String evidence,String beforeRun,String afterRun,Boolean originalPassed,Map<String,Boolean> neighbors){}
    private static final List<String> CHECKS=List.of("authorized","available","sourceExists","parsed","retrieved",
            "consistent","inContext","toolCorrect","formatCorrect","supported");
    private static final List<String> CAUSES=List.of("AUTH","SERVICE","MISSING_SOURCE","PARSE","RETRIEVAL",
            "CONFLICT","CONTEXT","TOOL","FORMAT","REASONING","UNKNOWN");
    private final AuthorizationService auth;
    private final FailureMapper db;
    private static final com.fasterxml.jackson.databind.ObjectMapper JSON=new com.fasterxml.jackson.databind.ObjectMapper();

    FailureReviewService(AuthorizationService auth,FailureMapper db){this.auth=auth;this.db=db;}

    private static void ref(String value){
        require(value!=null && value.matches("[a-zA-Z0-9_.:@-]{1,128}"),BAD_REQUEST);
    }
    private Scope scope(Principal actor,int project,String app){
        ref(app);
        auth.permit(actor,project,AuthorizationService.Action.WORKSPACE,true);
        String tenant=db.grant(project,app,actor.getName());
        require(tenant!=null,FORBIDDEN);
        return new Scope(project,app,actor.getName(),tenant);
    }
    private static String payload(Object input){
        try{return JSON.writeValueAsString(input);}
        catch(java.io.IOException e){throw new IllegalArgumentException(e);}
    }
    private static String proposal(Map<String,Boolean> observed){
        for(int i=0;i<CHECKS.size();i++){
            Boolean ok=observed.get(CHECKS.get(i));
            if(ok==null)return "UNKNOWN";
            if(!ok)return CAUSES.get(i);
        }
        return "UNKNOWN";
    }

    /** 同源同号只累计一次，缺少前置检查时不归为缺文档。 */
    public String signal(Principal actor,int p,String key,Signal input){
        var s=scope(actor,p,input.app());
        ref(input.topic());ref(input.source());ref(input.evidence());
        require(input.taskId()!=null && input.eventId()!=null && input.severity()>=1 && input.severity()<=4
                && Set.of("REOPEN","HANDOFF","FEEDBACK","REGRESSION","TOOL").contains(input.source())
                && input.observed()!=null && CHECKS.containsAll(input.observed().keySet()),BAD_REQUEST);
        String event=input.eventId().toString(),body=payload(input);
        String old=db.prior(s,key,input.source(),event,body);
        require(!"".equals(old),CONFLICT);
        if(old!=null)return old;
        String id=db.signal(s,input,proposal(input.observed()));
        require(id!=null,NOT_FOUND);
        require(db.record(s,id,key,input.source(),event,body)==1,CONFLICT);
        return id;
    }

    /** 责任人提交修复后由其他主体核对前后运行和非空邻题集。 */
    public String decide(Principal actor,int p,String key,String id,Decision input,boolean verify){
        var s=scope(actor,p,input.app());
        ref(input.evidence());ref(input.action());ref(input.cause());ref(input.owner());
        require(input.expectedRevision()>0 && CAUSES.contains(input.cause()) &&
                (verify?"VERIFIED".equals(input.action()):Set.of("TRIAGED","ASSIGNED","FIXED").contains(input.action())),BAD_REQUEST);
        if(verify || input.action().equals("FIXED"))ref(input.fix());
        else require(input.fix()==null,BAD_REQUEST);
        if(verify){
            ref(input.beforeRun());ref(input.afterRun());
            require(!input.beforeRun().equals(input.afterRun()) && Boolean.TRUE.equals(input.originalPassed())
                    && input.neighbors()!=null && !input.neighbors().isEmpty() && input.neighbors().size()<=100
                    && input.neighbors().values().stream().allMatch(Boolean.TRUE::equals),BAD_REQUEST);
            input.neighbors().keySet().forEach(FailureReviewService::ref);
        }else require(input.beforeRun()==null && input.afterRun()==null && input.originalPassed()==null && input.neighbors()==null,BAD_REQUEST);
        String body=payload(Map.of("caseId",id,"decision",input));
        String old=db.prior(s,key,null,null,body);
        require(!"".equals(old),CONFLICT);
        if(old!=null)return old;
        require(db.eligible(s,input.owner()),BAD_REQUEST);
        require(db.decide(s,id,input)!=null,CONFLICT);
        require(db.record(s,id,key,null,null,body)==1,CONFLICT);
        return id;
    }

    /** 按稳定编号翻页，队列变化时可重新读取当前状态。 */
    public String list(Principal actor,int p,String app,String state,String topic,UUID cursor){
        if(topic!=null)ref(topic);
        if(state!=null)ref(state);
        return db.list(scope(actor,p,app),state,topic,cursor==null?null:cursor.toString());
    }
}
