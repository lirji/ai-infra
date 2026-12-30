package ai.nexus;

import java.util.*;
import org.apache.ibatis.annotations.Mapper;

/** 技能只读取当前主体获准的目录和运行摘要。 */
@Mapper
public interface SkillMapper {
    record Target(String app, UUID taskId, UUID binding, String code, int revision, String purpose){}
    Integer lockProject(int p);
    List<Map<String,Object>> catalog(int p,String login,String app,String task);
    String submit(int p,String login,String key,Target target);
    Map<String,Object> result(int p,String login,String id);
}
