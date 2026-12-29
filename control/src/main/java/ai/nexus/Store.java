package ai.nexus;
import java.util.*;
import org.apache.ibatis.annotations.Mapper;
import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.baomidou.mybatisplus.annotation.*;

/** 对所有写入显式传入项目范围，避免通用更新绕过版本检查。 */
@Mapper
public interface Store extends BaseMapper<Store.Project> {
    @TableName("project")
    class Project { @TableId public Integer id; public String tenant,name; public Long revision; }
    /** 单次读取版本、准入规则、路由和仍有效的密钥。 */
    String gatewaySnapshot(boolean rollouts,boolean compact,String authEpoch,String routeEpoch);
    List<Map<String,Object>> keys(int p);
    List<Map<String,Object>> models(int p);
    List<Map<String,Object>> history(int p,int limit);
    /** 仅取首屏最新路由、最近五条请求与日累计。 */
    Map<String,Object> home(int p);
    /** 在当前事务中设置日汇总刷新锁等待上限。 */
    String limitRefresh();
    /** 跳过其他实例已领取的日期。 */
    long refreshDays();
    /** 多实例跳过其他控制面已领取的账期。 */
    long refreshLedger();
    record Backlog(String task,long days,long seconds) {}
    /** 仅查分桶和日期标记，监控抓取不直接访问数据库。 */
    List<Backlog> backlog();
    List<Map<String,Object>> usage(int p,int offset,String trace,Long micros,String after,int limit);
    Map<String,Object> totals(int p);
    Map<String,Object> policy();
    Map<String,Object> clusterPolicy();
    int register(int p,String provider,String model,String id);
    int issue(int p,String digest,String label,String id,int hours,String actor);
    /** 同一签发人的两把有效密钥按固定顺序加锁，旧密钥到期时间只能缩短一次。 */
    int transition(int p,String oldId,String nextId,String actor);
    int revoke(int p,String id,String issuer);
    /** 核对当前路由和最近一次正式业务评测。 */
    /** 单一语句读取候选的评测证据与当前版本。 */
    Map<String,Object> readiness(int p,String id);
    /** 发布事务内记录修订与实际评测来源。 */
    int recordRelease(int p,long rev);
    boolean businessReady(int p,long expected,String id,int percent);
    List<Map<String,Object>> businessReviews(int p);
    int cas(int p,long expected);
    int publish(int p,long rev,String id,String idem,int percent,boolean automatic);
    String lockCanary(int p,long revision);
    Map<String,Object> window(int p,long revision,String env);
    boolean canaryReady(int p,String env);
    Map<String,Object> previous(int p,String idem);
    long change(int p,String actor,String action,String target);
    int ack(long version);
    /** 首次确认返回微秒，重复或滞后确认返回 -1，冲突无返回行。 */
    Long ackNode(String node,long version);
    /** 同号、同内容的重投不触发二次更新或汇总重建。 */
    UsageReceipt.Acceptance ingest(UsageReceipt event);
}
