package ai.nexus;
import java.util.*;
import org.apache.ibatis.annotations.Mapper;

/** 运维读模型按项目隔离，写入操作与审计在同一事务完成。 */
@Mapper
public interface OpsMapper {
    /** 请求链路与变更元数据，仅供项目管理员排障。 */
    List<Map<String,Object>> diagnostics(int p);
    /** 只公开题库指纹与汇总分数，不返回问答原文。 */
    List<Map<String,Object>> experiments(int p);
    List<Map<String,Object>> sync();
    List<Map<String,Object>> groups(int p);
    int allocate(int p,String digest,String note,String actor,String items);
    List<Map<String,Object>> questions(int p);
    List<Map<String,Object>> jobs(int p);
    int addCase(int p,String question,String expected);
    int retire(int p,long id);
    int enqueue(int p);
    List<Map<String,Object>> points(int p);
    List<Map<String,Object>> lanes(int p);
    List<Map<String,Object>> dead(int p);
    List<Map<String,Object>> incidents(int p);
    List<Map<String,Object>> history(int p);
    List<Map<String,Object>> costs(int p);
    List<Map<String,Object>> owners(int p);
    List<Map<String,Object>> daily(int p);
    List<Map<String,Object>> unknown(int p);
    List<Map<String,Object>> invoices(int p);
    List<Map<String,Object>> periods(int p);
    List<Map<String,Object>> lines(int p,java.time.LocalDate start,java.time.LocalDate end,String filter,int offset);
    List<Map<String,Object>> patterns(int p);
    List<Map<String,Object>> routes(int p);
    List<Map<String,Object>> feedback(int p);
    List<Map<String,Object>> matches(int p);
    Map<String,Object> savings(int p);
    int reject(int p,String id,String actor);
    int invalidate(int p);
    List<Map<String,Object>> clusters(int p);
    List<Map<String,Object>> review(int p);
    List<Map<String,Object>> accepted(int p);
    List<Map<String,Object>> anomalies(int p);
    Map<String,Object> forecast(int p);
    int grade(int p,String id,String actor,int score,String note);
    int approve(int p,String id,String actor,String digest,java.math.BigDecimal usd,String note);
    String report(int p);
    int accept(int p,String id,String rule,String actor);
    int close(int p,String id,String resolution);
    int assign(int p,String id,String team,String person,int version);
}
