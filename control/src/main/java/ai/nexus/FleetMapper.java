package ai.nexus;

import java.util.*;
import org.apache.ibatis.annotations.Mapper;

/** 配额和实验按项目隔离，所有计时统一由数据库确定。 */
@Mapper
public interface FleetMapper {
    Map<String,Object> settings(int p);
    int update(int p,String strategy,int a,int b,int c,int rpm,int tpm,int parallel,boolean strict,long generation,java.math.BigDecimal cap);
    Integer lock(int p);
    /** 已取消的编号不能再次预留。 */
    int cancel(String id,int p);
    /** 同号取消和结算互斥，不扩大到整个项目。 */
    int lockRequest(String id);
    int closeUnused(String id,int p);
    boolean cancelled(String id,int p);
    int releaseUnused(String id,int p);
    int cacheHit(String id,int p,long generation);
    int acquire(String id,int p,int budget,long generation,int revision,int output,String owner);
    int settle(String id,int p,Integer actual);
    int save(String id,int p,String actor,String result);
    List<Map<String,Object>> runs(int p);
}
