package ai.nexus;

import io.micrometer.core.instrument.MeterRegistry;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

/** 仅合并所有字段都相同且仍在执行的回执。数据库仍负责跨进程的幂等和冲突判定。 */
@Component
final class ReceiptInbox {
    private final ConcurrentRequests<UsageReceipt,Void> requests;
    private final SettlementService settlement;

    ReceiptInbox(SettlementService settlement,MeterRegistry meters){
        this.settlement=settlement;
        requests=new ConcurrentRequests<>(meters.counter("nexus.receipt.coalesced")::increment,
                ()->new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE));
    }

    /** 首次调用经过 Spring 事务代理，提交成功后才能通知其他请求。失败不吞掉，重投仍查库。 */
    void settle(UsageReceipt event){
        requests.idempotent(event,()->{
            settlement.settle(event);
            return null;
        });
    }
}
