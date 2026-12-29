package ai.nexus;

import org.apache.ibatis.annotations.Mapper;
import ai.nexus.FailureReviewService.*;

/** 所有命令在同一项目锁和应用授权下核对。 */
@Mapper
public interface FailureMapper {
    /** 锁定项目及授权。 */
    String grant(int project,String app,String actor);
    /** 仅允许以当前租户的授权主体为责任人。 */
    boolean eligible(Scope s,String owner);
    /** 查找命令或原始信号的不可变回执。 */
    String prior(Scope s,String key,String source,String event,String payload);
    /** 合并同一任务的同类问题。 */
    String signal(Scope s,Signal input,String proposal);
    /** 审核与修复必须按版本前进。 */
    String decide(Scope s,String id,Decision input);
    /** 决定与变更通知原子落库。 */
    int record(Scope s,String id,String key,String source,String event,String payload);
    /** 分页只返回当前应用的脱敏摘要。 */
    String list(Scope s,String state,String topic,String cursor);
}
