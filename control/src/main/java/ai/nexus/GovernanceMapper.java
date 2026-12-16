package ai.nexus;
import java.util.*;
import org.apache.ibatis.annotations.Mapper;

/** 存储跨网关共享的准入记录和项目内不可变的工作室版本。 */
@Mapper
public interface GovernanceMapper {
    /** 全平台近十五分钟汇总，仅管理员可读。 */
    Map<String,Object> cockpit();
    /** 同一时间窗口下的缓存收益和已核生成费用。 */
    Map<String,Object> efficiency();
    /** 全局决策按小时、模型、状态、路由和缓存来源分别归并。 */
    List<Map<String,Object>> traffic(int minutes);
    /** 同时长的上一窗口用于计算环比。 */
    long previousCalls(int minutes);
    /** 仅汇总有供应商用量记录的前缀折扣。 */
    List<Map<String,Object>> discounts();
    /** 慢查询只展示等待类型，不读取 SQL 正文。 */
    List<Map<String,Object>> slow();
    List<Map<String,Object>> scans();
    List<Map<String,Object>> flow(int p);
    /** 已估费用与待核笔数独立呈现。 */
    List<Map<String,Object>> expenses();
    /** 关联同一项目、同一请求的决策与链路，变更仅提供时间线索。 */
    List<Map<String,Object>> evidence(int p);
    /** 完整分钟的项目负载和近七日按版本的结果。 */
    Map<String,Object> capacity(int p);
    List<Map<String,Object>> releases(int p);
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
