package ai.nexus;

import java.util.*;
import org.apache.ibatis.annotations.Mapper;

/** 运营报表仅返回汇总和脱敏编号。所有变更在项目锁内完成。 */
@Mapper
public interface SuiteMapper {
    Map<String,Object> plan(int p,String env);
    List<Map<String,Object>> requests(int p,String env);
    String submit(int p,String env,String actor,SuiteApi.Plan form);
    String author(int p,String env,String id);
    int decide(int p,String env,String id,String actor,String decision,int version);
    List<Map<String,Object>> compare();
    /** 按北京时间聚合项目调用，不返回正文或密钥。 */
    List<Map<String,Object>> insights(int p);
    List<Map<String,Object>> timeline(int p);
    List<Map<String,Object>> drift(int p);
    List<Map<String,Object>> tuning(int p);
    List<Map<String,Object>> expenses(int p,String month);
    List<Map<String,Object>> high(int p,String month);
    List<Map<String,Object>> reconcile(int p,String month);
    List<Map<String,Object>> reports(int p);
    List<Map<String,Object>> rollbacks(int p);
    List<Map<String,Object>> simulation(int p);
}
