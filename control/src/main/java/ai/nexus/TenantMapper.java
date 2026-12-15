package ai.nexus;

import java.util.*;
import java.math.BigDecimal;
import org.apache.ibatis.annotations.Mapper;

/** 授权查询以认证账号和服务端项目归属为准，不接收客户端角色。 */
@Mapper
public interface TenantMapper {
    String digest(String login);
    Integer lockScope(int p);
    boolean owns(int p,String key,String login);
    String role(String login,int p);
    List<Map<String,Object>> scopes(String login);
    List<Map<String,Object>> members(String tenant);
    List<Map<String,Object>> events(String tenant);
    int createTenant(String code,String title);
    int createProject(String tenant,String name,BigDecimal budget);
    int advance(String tenant,long version);
    int account(String login,String digest);
    int assign(String tenant,String login,String role,Integer project,String expires);
    int remove(String tenant,String login);
    int disable(String tenant,boolean enabled);
    int revoke(String tenant,String login);
    int record(String tenant,String actor,String action,String subject,String id);
}
