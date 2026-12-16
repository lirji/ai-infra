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
    public boolean create(byte[] fingerprint,SessionMapper.Entry entry){
        mapper.lockWorkspace(workspace);
        mapper.purge(workspace);
        return mapper.insert(workspace,fingerprint,entry)==1;
    }

    /** 不使用跨请求缓存，确保退出后其他控制面立即拒绝旧会话。 */
    public SessionMapper.Entry find(byte[] fingerprint){return mapper.find(workspace,fingerprint);}

    /** 重复撤销不产生副作用。 */
    public void revoke(byte[] fingerprint){mapper.revoke(workspace,fingerprint);}
}
