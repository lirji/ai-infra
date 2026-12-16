package ai.nexus;

import java.time.Instant;
import org.apache.ibatis.annotations.Mapper;

/** 只持久化联合摘要与身份绑定信息，不记录明文凭据或项目权限。 */
@Mapper
public interface SessionMapper {
    record Entry(String login, String subject, byte[] binding, Instant expires) {}

    /** 同一工作区的签发串行计数，跨进程共用容量限制。 */
    int lockWorkspace(String workspace);
    int purge(String workspace);
    int insert(String workspace, byte[] fingerprint, Entry entry,String browser);
    java.util.List<java.util.Map<String,Object>> active(String workspace,byte[] self);
    int terminate(String workspace,String id,byte[] self);
    int seal(String workspace, byte[] fingerprint, SessionVault.Sealed proof);
    SessionVault.Sealed proof(String workspace, byte[] fingerprint);
    Entry find(String workspace, byte[] fingerprint);
    int revoke(String workspace, byte[] fingerprint);
}
