package ai.nexus;

import java.security.Principal;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import static ai.nexus.AccessChecks.require;
import static org.springframework.http.HttpStatus.*;
import ai.nexus.AnalysisJobMapper.Scope;

/** 每个短事务重新核对成员和原授权。只读核查不占用模型预算，也不执行领域写入。 */
@Service
public class AnalysisJobService {
    private final AuthorizationService auth;
    private final AnalysisJobMapper db;

    AnalysisJobService(AuthorizationService auth,AnalysisJobMapper db){
        this.auth=auth;
        this.db=db;
    }

    private Scope scope(Principal actor,int project,String app){
        require(app!=null && app.matches("[a-zA-Z0-9_.:-]{1,128}"),BAD_REQUEST);
        auth.permit(actor,project,AuthorizationService.Action.WORKSPACE,true);
        var scope=new Scope(project,actor.getName(),app);
        require(db.grant(scope)!=null,FORBIDDEN);
        return scope;
    }

    /** 受理键复用只允许同一任务、应用与不可变投影。 */
    @Transactional(timeout=5)
    public String submit(Principal actor,int project,String app,String key,String task,long target){
        var scope=scope(actor,project,app);
        var previous=db.submitted(scope,key,task,target);
        if(previous!=null){
            require(!previous.isEmpty(),CONFLICT);
            return previous;
        }
        require(db.activeGeneration()!=null,SERVICE_UNAVAILABLE);
        require(db.queued(project)<20,TOO_MANY_REQUESTS);
        var id=db.submit(scope,key,task,target);
        require(id!=null,NOT_FOUND);
        db.notifyChange(project,id);
        return id;
    }

    /** 领取与完成分开提交。失租的队列修订变化后调用方须重新读取。 */
    @Transactional(timeout=5)
    public Long claim(Principal actor,int project,String app,String id,long revision){
        var scope=scope(actor,project,app);
        // 首次领取和完成各推进一次修订。已完成的同体重投只查原结果，不需要重新放行。
        if(db.completed(scope,id,revision)) return null;
        require(db.activeGeneration()!=null,SERVICE_UNAVAILABLE);
        db.expire(project);
        var epoch=db.claim(scope,id,revision);
        // 过期回收必须先提交，冲突由 API 在事务结束后返回。
        return epoch==null ? 0L : epoch;
    }

    /** 旧代、失权或被取消后，核查结果均不能覆盖新状态。 */
    @Transactional(timeout=10)
    public void finish(Principal actor,int project,String app,String id,long epoch){
        var scope=scope(actor,project,app);
        require(db.activeGeneration()!=null,SERVICE_UNAVAILABLE);
        require(db.finish(scope,id,epoch)==1,CONFLICT);
        db.notifyChange(project,id);
    }

    /** 取消键只可在同一作业原修订重放。 */
    @Transactional(timeout=5)
    public void cancel(Principal actor,int project,String app,String id,String key,long revision){
        var scope=scope(actor,project,app);
        require(db.read(scope,id)!=null,NOT_FOUND);
        var previous=db.canceled(scope,key);
        if(previous!=null){
            require(previous.equals(id+":"+revision),CONFLICT);
            return;
        }
        require(db.cancel(scope,id,key,revision)==1,CONFLICT);
        db.notifyChange(project,id);
    }

    /** 任务号不能代替当前授权。 */
    @Transactional(timeout=5)
    public String read(Principal actor,int project,String app,String id){
        var result=db.read(scope(actor,project,app),id);
        require(result!=null,NOT_FOUND);
        return result;
    }
}
