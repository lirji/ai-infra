package ai.nexus;

import io.micrometer.core.instrument.MeterRegistry;
import java.nio.ByteBuffer;
import java.time.Duration;
import org.springframework.dao.QueryTimeoutException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import io.micrometer.observation.Observation;
import io.micrometer.observation.ObservationRegistry;

/** 共享会话的授权事实只从主库读取，主库异常时不回退到进程缓存。 */
@Service
public class SessionStore {
    private final SessionMapper mapper;
    private final ObservationRegistry registry;
    static final String WORKSPACE=System.getenv().getOrDefault("NEXUS_WORKSPACE","local");

    private final AccountMapper accounts;
    private final boolean withProof;

    private final ConcurrentRequests<ByteBuffer,SessionMapper.Entry> lookups;
    private static final Duration ARRIVALS=Duration.ofMillis(1);

    public SessionStore(SessionMapper mapper,AccountMapper accounts,MeterRegistry meters,Enterprise enterprise,
                        ObservationRegistry registry){
        this.registry=registry;
        withProof=enterprise.vault!=null;
        lookups=new ConcurrentRequests<>(meters.counter("nexus.session.coalesced")::increment,
                ()->new QueryTimeoutException("会话查询超时"));
        this.mapper=mapper;
        this.accounts=accounts;
    }

    /** 数据库分配唯一容量槽，提交成功后方可下发 Cookie。 */
    @Transactional(timeout=3)
    public boolean create(byte[] fingerprint,SessionMapper.Entry entry,SessionClient client,SessionVault.Sealed proof){
        mapper.purge(WORKSPACE,8);
        if(mapper.insert(WORKSPACE,fingerprint,entry,client)!=1)return false;
        // 凭据与父会话一起提交，失败不得产生无法复核的半成品会话。
        if(proof!=null && mapper.seal(WORKSPACE,fingerprint,proof)!=1)
            throw new IllegalStateException("中央会话凭据写入失败");
        if(accounts.login(WORKSPACE,fingerprint)!=1)throw new IllegalStateException("登录日志写入失败");
        if("admin".equals(entry.login()))accounts.reset(WORKSPACE);
        return true;
    }

    /** 不返回凭据、绑定摘要和企业主体。 */
    public java.util.List<java.util.Map<String,Object>> active(byte[] self){return mapper.active(WORKSPACE,self);}
    /** 条件删除避免撤销当前会话，重复操作返回冲突。 */
    public boolean terminate(String id,byte[] self,String actor){
        return accounts.end(WORKSPACE,self,id,null,actor,"ADMIN_TERMINATE")==1;
    }

    void touch(byte[] fp){accounts.touch(WORKSPACE,fp);}

    /** 仅相同联合摘要在查询开始前可同批读取，退出后新请求一定重新查库。后续身份绑定仍逐请求复核。 */
    public SessionMapper.Entry find(byte[] fingerprint){
        // 等待合并查询的请求没有独立 SQL。标明读取方式，禁止把指纹或主体放入追踪。
        var lookup=Observation.createNotStarted("nexus.session.lookup",registry).start();
        boolean[] owner={false};
        boolean success=false;
        try(var scope=lookup.openScope()){
            var result=lookups.read(ByteBuffer.wrap(fingerprint).asReadOnlyBuffer(),ARRIVALS,null,()->{
                owner[0]=true;
                return mapper.find(WORKSPACE,fingerprint,withProof);
            });
            success=true;
            return result;
        }finally{
            lookup.lowCardinalityKeyValue("read",owner[0]?"database":success?"coalesced":"unknown")
                    .lowCardinalityKeyValue("outcome",success?"success":"failure").stop();
        }
    }

    /** 重复撤销不产生副作用。 */
    public void revoke(byte[] fingerprint,String event){accounts.end(WORKSPACE,fingerprint,null,null,null,event);}
}
