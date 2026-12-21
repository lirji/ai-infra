package ai.nexus;


import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 预算判定、取消和分钟配额使用同一项目锁。 */
@Service
public class BillingReservationService {
    private final FleetMapper fleet;
    BillingReservationService(FleetMapper fleet){this.fleet=fleet;}

    /** 复用项目锁，将缓存命中与普通预留串行计入分钟窗口。 */
    @Transactional(timeout=2)
    public void cacheHit(Hold h) {
        AccessChecks.require(h.id()!=null && fleet.lock(h.project())!=null,HttpStatus.BAD_REQUEST);
        fleet.lockRequest(h.id().toString());
        AccessChecks.require(fleet.cacheHit(h.id().toString(),h.project(),h.generation())==1,HttpStatus.TOO_MANY_REQUESTS);
    }

    /** 项目额度先锁定，写入预留前再与同号结算和取消串行，避免持有行锁时反向等待。 */
    @Transactional(timeout=2)
    public void reserve(Hold h) {
        AccessChecks.require(h.id()!=null && h.budget()>0 && h.output()>=0 && h.output()<=h.budget() && fleet.lock(h.project())!=null,HttpStatus.BAD_REQUEST);
        AccessChecks.require(!"1".equals(System.getenv("NEXUS_LIVE"))||h.key()!=null,HttpStatus.BAD_REQUEST);
        fleet.lockRequest(h.id().toString());
        AccessChecks.require(fleet.acquire(h.id().toString(),h.project(),h.budget(),h.generation(),h.revision(),h.output(),h.key()==null?null:h.key().toString())==1,HttpStatus.TOO_MANY_REQUESTS);
    }

    /** 仅释放未调用生成模型的预留，保留一分钟请求计数。 */
    @Transactional(timeout=2)
    public void releaseUnused(Hold h){
        AccessChecks.require(h.id()!=null && fleet.lock(h.project())!=null,HttpStatus.BAD_REQUEST);
        fleet.lockRequest(h.id().toString());
        AccessChecks.require(fleet.releaseUnused(h.id().toString(),h.project())==1,HttpStatus.CONFLICT);
    }

    /** 重复取消只确认本项目凭据，已结算的编号拒绝撤销。 */
    @Transactional(timeout=2)
    public void cancel(Hold h){
        AccessChecks.require(h.id()!=null && fleet.lock(h.project())!=null,HttpStatus.BAD_REQUEST);
        String id=h.id().toString();
        fleet.lockRequest(id);
        if(fleet.cancel(id,h.project())==1){
            fleet.closeUnused(id,h.project());
        }else{
            AccessChecks.require(fleet.cancelled(id,h.project()),HttpStatus.CONFLICT);
        }
    }
}
