package ai.nexus;

import java.util.*;
import org.apache.ibatis.annotations.Mapper;

/** 每条聚合与明细查询都绑定已鉴权项目，评测题库只含公共合成样本。 */
@Mapper
public interface InsightsMapper {
    Map<String,Object> quality(int p);
    List<Map<String,Object>> costs(int p,int days);
    List<Map<String,Object>> cases();
    List<Map<String,Object>> samples(int p);
    void save(int p,String run,String code,String variant,boolean passed,long duration);
    int record(String run,String request,String model,boolean passed);
}
