package ai.nexus;
import java.util.*;
import org.apache.ibatis.annotations.Mapper;

/** 存储跨网关共享的准入记录和项目内不可变的工作室版本。 */
@Mapper
public interface GovernanceMapper {
    Map<String,Object> guard(int p);
    int save(int p,GovernanceApi.Guard g);
    int event(int p,String request,String kind,String action);
    List<Map<String,Object>> risks(int p);
    int clean(int p);
    String previous(int p,String owner,String digest);
    boolean available(int p,String owner,String model);
    int claim(int p,String owner,String digest,String request,String model);
    List<Map<String,Object>> documents(int p,String kind);
    int append(int p,GovernanceApi.Document d,String actor);
    List<Map<String,Object>> report(int p);
    List<Map<String,Object>> costs(int p);
    List<Map<String,Object>> failures(int p);
    List<Map<String,Object>> database();
}
