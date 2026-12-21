package ai.nexus;

import java.math.BigDecimal;

/** 用于策略恢复的不可变归档，恢复仍须校验当前版本。 */
public record ArchivedPolicy(int version,int gap,BigDecimal cutoff,Boolean shadow,int warning,String run) {}
