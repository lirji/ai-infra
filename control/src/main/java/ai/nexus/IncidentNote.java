package ai.nexus;

import java.util.UUID;

/** 当前项目内已执行的处置和人工结论。 */
public record IncidentNote(UUID request,String remedy,String outcome) {}
