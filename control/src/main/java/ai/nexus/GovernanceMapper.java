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
    String strategies(long version);
    Map<String,Object> receipt(int p,String owner,String request);
    int profile(int p,GovernanceApi.Profile d);
    List<Map<String,Object>> profiles(int p);
    List<Map<String,Object>> events(int p);
    Map<String,Object> queueHealth(int p);
    List<Map<String,Object>> tickets(int p);
    List<Map<String,Object>> daily(int p);
    List<Map<String,Object>> traces(int p,String search);
    List<Map<String,Object>> quality(int p);
    List<Map<String,Object>> changes(int p);
    List<Map<String,Object>> expiry(int p);
    List<Map<String,Object>> savings(int p);
    int clean();
    int deliver();
    long oldest();
    int guardLock(int p,boolean write);
    int scopeLock(int p,String scope);
    Map<String,Object> previous(int p,String owner,String digest);
    boolean available(int p,String owner,String model);
    int claim(int p,String owner,String digest,String request,String model,String fingerprint);
    List<Map<String,Object>> documents(int p,String kind);
    int append(int p,GovernanceApi.Document d,String actor);
    List<Map<String,Object>> report(int p);
    List<Map<String,Object>> costs(int p);
    List<Map<String,Object>> failures(int p);
    List<Map<String,Object>> database();
}
