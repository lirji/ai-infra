package ai.nexus;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 共享会话的授权事实只从主库读取，主库异常时不回退到进程缓存。 */
@Service
public class SessionStore {
    private final SessionMapper mapper;
    private final String workspace=System.getenv().getOrDefault("NEXUS_WORKSPACE","local");

    private final AccountMapper accounts;

    public SessionStore(SessionMapper mapper,AccountMapper accounts){this.mapper=mapper;this.accounts=accounts;}

    /** 锁、过期清理和限额插入必须处于同一事务，提交成功后方可下发 Cookie。 */
    @Transactional(timeout=3)
    public boolean create(byte[] fingerprint,SessionMapper.Entry entry,AccountApi.Client client,SessionVault.Sealed proof){
        mapper.lockWorkspace(workspace);
        mapper.purge(workspace);
        if(mapper.insert(workspace,fingerprint,entry,client)!=1)return false;
        // 凭据与父会话一起提交，失败不得产生无法复核的半成品会话。
        if(proof!=null && mapper.seal(workspace,fingerprint,proof)!=1)
            throw new IllegalStateException("中央会话凭据写入失败");
        if(accounts.login(workspace,fingerprint)!=1)throw new IllegalStateException("登录日志写入失败");
        if("admin".equals(entry.login()))accounts.reset(workspace);
        return true;
    }

    /** 不返回凭据、绑定摘要和企业主体。 */
    public java.util.List<java.util.Map<String,Object>> active(byte[] self){return mapper.active(workspace,self);}
    /** 条件删除避免撤销当前会话，重复操作返回冲突。 */
    public boolean terminate(String id,byte[] self,String actor){
        return accounts.end(workspace,self,id,null,actor,"ADMIN_TERMINATE")==1;
    }

    void touch(byte[] fp){accounts.touch(workspace,fp);}

    /** 不使用跨请求缓存，确保退出后其他控制面立即拒绝旧会话。 */
    public SessionMapper.Entry find(byte[] fingerprint){return mapper.find(workspace,fingerprint);}

    SessionVault.Sealed proof(byte[] fingerprint){return mapper.proof(workspace,fingerprint);}

    /** 重复撤销不产生副作用。 */
    public void revoke(byte[] fingerprint,String event){accounts.end(workspace,fingerprint,null,null,null,event);}
}
