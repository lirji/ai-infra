package ai.nexus;

import java.util.*;
import org.apache.ibatis.annotations.Mapper;

/** 运营报表仅返回汇总和脱敏编号。所有变更在项目锁内完成。 */
@Mapper
public interface SuiteMapper {
    /** 从本项目实际异常生成不可变的处置记录。 */
    String note(int p,String env,String actor,SuiteApi.Note entry);
    /** 读取当前环境近期处置历史。 */
    List<Map<String,Object>> notes(int p,String env);
    /** 按原始序号导出一个已投递的事件批次。 */
    List<Map<String,Object>> archive(int p,int days,boolean lock);
    /** 仅移除已在同一事务核验过的事件副本。 */
    int prune(int p,int days,List<Long> ids);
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
