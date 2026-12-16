package ai.nexus;

import java.util.*;
import java.math.BigDecimal;
import org.apache.ibatis.annotations.Mapper;

/** 授权查询以认证账号和服务端项目归属为准，不接收客户端角色。 */
@Mapper
public interface TenantMapper {
    /** 将项目授权和策略状态固定在同一个语句快照。 */
    Map<String,Object> pulse(String login,int p,boolean live);
    String digest(String login);
    Integer lockScope(int p);
    boolean owns(int p,String key,String login);
    Map<String,Object> role(String login,int p);
    List<Map<String,Object>> roles(String tenant);
    int saveRole(String tenant,String role,String name,String actions,int hours);
    int deleteRole(String tenant,String role);
    int revokeRole(String tenant,String role);
    int bind(String issuer,String subject,String login);
    String resolve(String issuer,String subject);
    List<Map<String,Object>> scopes(String login);
    List<Map<String,Object>> members(String tenant);
    List<Map<String,Object>> events(String tenant);
    int createTenant(String code,String title);
    int createProject(String tenant,String name,BigDecimal budget);
    int advance(String tenant,long version);
    int account(String login,String digest);
    int assign(String tenant,String login,String role,String projects,String starts,String expires);
    int remove(String tenant,String login);
    int disable(String tenant,boolean enabled);
    int revoke(String tenant,String login);
    int record(String tenant,String actor,String action,String subject,String id);
}
