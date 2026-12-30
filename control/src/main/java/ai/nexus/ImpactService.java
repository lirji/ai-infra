package ai.nexus;

import java.security.Principal;
import java.util.*;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.*;
import static ai.nexus.AccessChecks.require;
import static org.springframework.http.HttpStatus.*;

/** 只允许在已核项目范围查看摘要及提交本人决定，不能经此接口登记评测或变更授权。 */
@Service
public class ImpactService {
    record Vote(String fingerprint,Boolean approved) {}
    private final ImpactMapper db;
    private final AuthorizationService auth;
    ImpactService(ImpactMapper db,AuthorizationService auth){this.db=db;this.auth=auth;}

    /** 不返回真值、运行正文或评审账号。 */
    @Transactional(readOnly=true,timeout=5)
    public Map<String,Object> summary(Principal actor,int p,UUID trial){
        auth.permit(actor,p,AuthorizationService.Action.RELEASE,false);
        var row=db.summary(p,trial.toString(),actor.getName());
        require(row!=null,NOT_FOUND);
        return row;
    }

    /** 只允许原样重投。同人不同账号不能投第二票，改判需要新的试验编号。 */
    @Transactional(timeout=5)
    public void vote(Principal actor,int p,UUID trial,Vote vote){
        auth.permit(actor,p,AuthorizationService.Action.RELEASE,true);
        require(vote.fingerprint()!=null && vote.fingerprint().matches("[0-9a-f]{64}") && vote.approved()!=null,BAD_REQUEST);
        String id=trial.toString();
        require(db.lockProject(p)!=null && db.lockTrial(p,id),NOT_FOUND);
        require(db.vote(p,id,actor.getName(),vote.fingerprint(),vote.approved())==1,CONFLICT);
    }

    /** 按原路由父修订核对幂等重投，禁止换评测号复用旧回执。 */
    void verifyReplay(int p,long revision,UUID trial){
        require(Objects.equals(db.consumedModel(p,revision),trial==null?null:trial.toString()),CONFLICT);
    }

    /** 必须加入原发布事务。未登记项目保留原流程，已登记项目缺票、失权和材料变化时阻断。 */
    @Transactional(propagation=Propagation.MANDATORY)
    public void consume(Principal actor,int p,UUID trial,String kind,String target,int percent){
        require(db.lockProject(p)!=null,NOT_FOUND);
        if(!db.enrolled(p)){
            require(trial==null,PRECONDITION_FAILED);
            return;
        }
        require(trial!=null && db.lockTrial(p,trial.toString()),PRECONDITION_FAILED);
        for(String reviewer:db.reviewers(p,trial.toString()))
            require(auth.mayReviewRelease(reviewer,p),PRECONDITION_FAILED);
        require(db.consume(p,trial.toString(),kind,target,percent,actor.getName())==1,PRECONDITION_FAILED);
    }
}
