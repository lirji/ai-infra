package ai.nexus;

/** 工作室按类型和版本追加的提示词或数据集。 */
public record StudioDocument(String kind,String name,int version,String body) {}
