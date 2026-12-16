package ai.nexus;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 共享会话的授权事实只从主库读取，主库异常时不回退到进程缓存。 */
@Service
public class SessionStore {
    private final SessionMapper mapper;
    private final String workspace=System.getenv().getOrDefault("NEXUS_WORKSPACE","local");

    public SessionStore(SessionMapper mapper){this.mapper=mapper;}

    /** 锁、过期清理和限额插入必须处于同一事务，提交成功后方可下发 Cookie。 */
    @Transactional(timeout=3)
    public boolean create(byte[] fingerprint,SessionMapper.Entry entry,String browser,SessionVault.Sealed proof){
        mapper.lockWorkspace(workspace);
        mapper.purge(workspace);
        if(mapper.insert(workspace,fingerprint,entry,browser)!=1)return false;
        // 凭据与父会话一起提交，失败不得产生无法复核的半成品会话。
        if(proof!=null && mapper.seal(workspace,fingerprint,proof)!=1)
            throw new IllegalStateException("中央会话凭据写入失败");
        return true;
    }

    /** 不返回凭据、绑定摘要和企业主体。 */
    public java.util.List<java.util.Map<String,Object>> active(byte[] self){return mapper.active(workspace,self);}
    /** 条件删除避免撤销当前会话，重复操作返回冲突。 */
    public boolean terminate(String id,byte[] self){return mapper.terminate(workspace,id,self)==1;}

    /** 不使用跨请求缓存，确保退出后其他控制面立即拒绝旧会话。 */
    public SessionMapper.Entry find(byte[] fingerprint){return mapper.find(workspace,fingerprint);}

    SessionVault.Sealed proof(byte[] fingerprint){return mapper.proof(workspace,fingerprint);}

    /** 重复撤销不产生副作用。 */
    public void revoke(byte[] fingerprint){mapper.revoke(workspace,fingerprint);}
}
