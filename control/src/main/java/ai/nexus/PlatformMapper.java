package ai.nexus;

import java.math.BigDecimal;
import java.util.*;
import org.apache.ibatis.annotations.Mapper;

/** 所有业务查询绑定项目，节点心跳仅提供给管理员。 */
@Mapper
public interface PlatformMapper {
    List<Map<String,Object>> nodes();
    Map<String,Object> policy(int p);
    List<Map<String,Object>> decisions(int p);
    List<Map<String,Object>> sources(int p);
    List<Map<String,Object>> keys(int p);
    List<Map<String,Object>> prompts(int p);
    List<Map<String,Object>> scores(int p);
    List<Map<String,Object>> datasets(int p);
    List<Map<String,Object>> cases(int p,String run,String category,int start,int after);
    int archive(int p,int version);
    List<Map<String,Object>> history(int p);
    ArchivedPolicy snapshot(int p,int version);
    int configure(int p,int version,int gap,BigDecimal cutoff,boolean shadow,int warning,String run);
    int publish(int p,int version,String body,int percent,String actor);
    int cap(int p,String id,BigDecimal previous,BigDecimal amount);
}
