package ai.nexus;

import org.apache.ibatis.annotations.Mapper;

/** 一个项目最多一个运行中的工单核查。作业不接受命令、文件路径和外部地址。 */
@Mapper
public interface AnalysisJobMapper {
    /** 主体从登录状态解析。 */
    record Scope(int project,String actor,String app) {}
    /** 锁定当前有效的任务读取授权。 */
    Long grant(Scope scope);
    /** 同一受理键只对应一组任务和版本。 */
    String submitted(Scope scope,String key,String task,long target);
    /** 在本次短事务内锁住开放的只读通道，停用操作等待当前提交完成。 */
    Long activeGeneration();
    /** 核查待运行容量。 */
    int queued(int project);
    /** 受理和事件在同一事务内保存。 */
    String submit(Scope scope,String key,String task,long target);
    /** 按原提交人与当前授权重新读取。 */
    String read(Scope scope,String id);
    /** 释放已经失租的只读计算槽，旧执行者不能提交。 */
    int expire(int project);
    /** 领取指定任务，核对修订。 */
    Long claim(Scope scope,String id,long revision);
    /** 成功回执只匹配原领取修订，失租前的过期请求不算重投。 */
    boolean completed(Scope scope,String id,long revision);
    /** 仅允许有效代际在原授权存续时保存统计。 */
    int finish(Scope scope,String id,long epoch);
    /** 按预期版本取消，重放不再写事件。 */
    int cancel(Scope scope,String id,String key,long revision);
    /** 验证重放的取消操作。 */
    String canceled(Scope scope,String key);
    /** 只发布作业号，监听者仍须重新鉴权。 */
    int notifyChange(int project,String id);
}
