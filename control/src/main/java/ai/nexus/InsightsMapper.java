package ai.nexus;

import java.util.*;
import org.apache.ibatis.annotations.Mapper;

/** 每条聚合与明细查询都绑定已鉴权项目，评测题库只含公共合成样本。 */
@Mapper
public interface InsightsMapper {
    /** 管理员诊断只返回本库当前服务账号的汇总，不采集 SQL 正文。 */
    Map<String,Object> databaseActivity();
    List<Map<String,Object>> ledger(int p,java.time.LocalDate day);
    Map<String,Object> quality(int p);
    List<Map<String,Object>> costs(int p,int days);
    List<Map<String,Object>> cases();
    List<Map<String,Object>> samples(int p);
    void save(int p,String run,String code,String variant,boolean passed,long duration);
    /** 试卷和答案由版本化题库提供。 */
    Map<String,String> paper();
    /** 成本、时延和模型只取项目账本。 */
    int grade(String run,String request,String model,boolean passed,String details);
    int record(String run,String request,String model,boolean passed);
}
