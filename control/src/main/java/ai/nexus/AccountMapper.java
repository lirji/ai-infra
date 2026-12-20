package ai.nexus;

import java.util.*;
import org.apache.ibatis.annotations.Mapper;

/** 活动日志、个人资料和在线设备共用控制台的工作区边界。 */
@Mapper
public interface AccountMapper {
    int touch(String workspace,byte[] fp);
    int login(String workspace,byte[] fp);
    int end(String workspace,byte[] fp,String id,String owner,String actor,String event);
    Map<String,Object> summary(String workspace,String login,byte[] fp);
    List<Map<String,Object>> devices(String workspace,String login,byte[] fp);
    List<Map<String,Object>> events(String workspace,String login);
    Map<String,Object> profile(String workspace,String login);
    int save(String workspace,String login,String nickname,String avatar);
    int rejected(String workspace,String login,String event,AccountApi.Client client,boolean warning);
    boolean locked(String workspace);
    int failed(String workspace);
    int reset(String workspace);
}
