package ai.nexus;

/** 网关防护配置快照，版本用于比较后写入。 */
public record GatewayGuard(int version,String mode,Boolean outbound,Boolean injection,Boolean inspect,
                        int keyRpm,int modelRpm,String allow,String preference) {}
