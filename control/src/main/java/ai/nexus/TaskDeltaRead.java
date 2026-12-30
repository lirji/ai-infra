package ai.nexus;

/** 受限离线作业的私有子进程。变更内容只传入复算进程，管理接口与公开命令不返回这些字段。 */
public final class TaskDeltaRead {
    private TaskDeltaRead() {}

    /** 每页单独锁定所属项目并重查来源、清单及阻断。事务内不等待管道消费。 */
    public static void main(String[] args) {
        try {
            if (System.console()!=null) throw new IllegalArgumentException();
            var entry=TaskValueImport.input();
            if (!"LOAD_DELTA".equals(entry.action()) || entry.expected()<1 || entry.expected()>1000)
                throw new IllegalArgumentException();
            String payload;
            try (var session=TaskValueImport.sessions().openSession(false)) {
                var mapper=session.getMapper(TaskValueMapper.class);
                if (mapper.lockProject(entry.project(),entry.tenant())==null || mapper.blocked(entry))
                    throw new IllegalStateException();
                payload=mapper.loadDelta(entry);
                if (payload==null) throw new IllegalStateException();
            }
            System.out.write(payload.getBytes(java.nio.charset.StandardCharsets.UTF_8));
            System.out.flush();
        } catch (Exception failure) {
            System.err.println("TASK_IMPORT_REJECTED");
            System.exit(2);
        }
    }
}
