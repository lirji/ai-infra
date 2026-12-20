package ai.nexus;

import java.util.Set;

/** 隔离试点的 SDK 扩展点。普通控制面包不引入治理平台依赖。 */
public interface MonitorScope {
    /** 返回本次请求已经校验的指定项目集合，中央明确拒绝时集合为空。 */
    record Plan(String decisionId,long policy,long directory,Set<String> projects) {}
    /** 调用方仅提供已经验证的用户令牌和成员引用。 */
    Plan read(String token,String member,String requestId);
}
