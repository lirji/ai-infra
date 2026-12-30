package ai.nexus;

import java.util.*;
import org.apache.ibatis.annotations.Mapper;

/** 项目行串行化登记、组织修订、投票与发布。 */
@Mapper
public interface ImpactMapper {
    Integer lockProject(int p);
    String consumedModel(int p,long revision);
    boolean enrolled(int p);
    boolean lockTrial(int p,String trial);
    Map<String,Object> summary(int p,String trial,String login);
    int vote(int p,String trial,String login,String fingerprint,boolean approved);
    List<String> reviewers(int p,String trial);
    int consume(int p,String trial,String kind,String target,int percent,String login);
}
