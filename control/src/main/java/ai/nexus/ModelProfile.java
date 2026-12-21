package ai.nexus;

import java.util.UUID;

/** 模型上下文和流式能力的版本化配置。 */
public record ModelProfile(UUID deployment,int version,int limit,Boolean streaming,Boolean enabled) {}
