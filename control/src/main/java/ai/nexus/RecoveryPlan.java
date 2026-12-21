package ai.nexus;

import java.math.BigDecimal;

/** 恢复方案草案，不携带审批人的身份。 */
public record RecoveryPlan(int version,int samples,int failures,int cooldown,BigDecimal monthly) {}
