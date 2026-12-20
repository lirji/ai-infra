package ai.nexus;

import java.util.UUID;

/** 内部预留、缓存配额与取消操作共用的请求标识。 */
record Hold(UUID id,int project,int budget,long generation,int revision,int output,UUID key){}
