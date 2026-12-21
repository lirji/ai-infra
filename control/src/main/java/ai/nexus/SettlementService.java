package ai.nexus;

import java.util.*;
import java.security.Principal;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import static ai.nexus.AccessChecks.require;

/** 终态幂等写入、结算与灰度回退共享同一事务。 */
@Service
public class SettlementService {
    private final Store db;
    private final FleetMapper fleet;
    SettlementService(Store db,FleetMapper fleet){this.db=db;this.fleet=fleet;}

    /** 同号不同内容返回冲突。输入和输出必须同时已知或同时未知。 */
    @Transactional
    public void settle(UsageReceipt event){
        require(event.id()!=null && event.key()!=null && event.project()>0 && event.revision()>0
            && event.outcome()!=null && (event.input()==null)==(event.output()==null),HttpStatus.BAD_REQUEST);
        Integer actual=null;
        if(event.input()!=null){
            require(event.input()>=0 && event.output()>=0 && event.input()<=Integer.MAX_VALUE-event.output(),HttpStatus.BAD_REQUEST);
            actual=event.input()+event.output();
        }
        require(event.cached()==null || event.input()!=null && event.cached()>=0 && event.cached()<=event.input(),HttpStatus.BAD_REQUEST);
        // 让取消与同号回执在锁授予后读取最新已提交状态，避免已撤销请求被补记。
        fleet.lockRequest(event.id().toString());
        var result=db.ingest(event);
        if(result==UsageReceipt.Acceptance.REPLAY)return;
        require(result==UsageReceipt.Acceptance.APPLIED,HttpStatus.CONFLICT);
        fleet.settle(event.id().toString(),event.project(),actual);
        if(event.outcome()==UsageReceipt.Outcome.FAILED || event.outcome()==UsageReceipt.Outcome.SUCCEEDED)
            evaluate(event.project(),event.revision());
    }
    /** 仅对仍在灰度的版本检查已批准窗口内的明确终态，避免晚到的旧版本故障反复回滚。 */
    private void evaluate(int project,long revision){
        String stable=db.lockCanary(project,revision);
        if(stable==null)return;
        var window=db.window(project,revision,PolicyService.ENV);
        if(((Number)window.get("samples")).intValue()<((Number)window.get("required")).intValue() ||
           ((Number)window.get("failures")).intValue()<((Number)window.get("threshold")).intValue())return;
        require(db.cas(project,revision)==1,HttpStatus.CONFLICT);
        require(db.publish(project,revision+1,stable,UUID.randomUUID().toString(),100,true)==1,HttpStatus.CONFLICT);
        db.change(project,"system","AUTO_ROLLBACK",stable);
    }
}
