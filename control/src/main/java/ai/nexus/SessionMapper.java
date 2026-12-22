package ai.nexus;

import java.time.Instant;
import org.apache.ibatis.annotations.Mapper;

/** 只持久化联合摘要与身份绑定信息，不记录明文凭据或项目权限。 */
@Mapper
public interface SessionMapper {
    record Entry(String login, String subject, byte[] binding, Instant expires, boolean seenDue,
                 String keyId, byte[] nonce, byte[] ciphertext) {
        // 证明只在本次鉴权中解封，不进入会话列表和响应。
        SessionVault.Sealed proof(){
            return keyId==null ? null : new SessionVault.Sealed(keyId,nonce,ciphertext);
        }
    }

    /** 后台和签发路径共享按批回收，已锁定会话留给下一轮。 */
    int purge(String workspace,int limit);
    int insert(String workspace, byte[] fingerprint, Entry entry,SessionClient client);
    java.util.List<java.util.Map<String,Object>> active(String workspace,byte[] self);
    int seal(String workspace, byte[] fingerprint, SessionVault.Sealed proof);
    Entry find(String workspace, byte[] fingerprint,boolean withProof);
}
