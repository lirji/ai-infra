package ai.nexus;

/** 受限离线作业的私有子进程。变更内容只传入复算进程，管理接口与公开命令不返回这些字段。 */
public final class TaskDeltaRead {
    private TaskDeltaRead() {}

    /** 每页单独锁定所属项目并重查来源、清单及阻断。事务内不等待管道消费。 */
    public static void main(String[] args) {
        try {
            if (System.console()!=null) throw new IllegalArgumentException();
            var entry=TaskValueImport.input();
            if (!"LOAD_DELTA".equals(entry.action()) || entry.start()<1 || entry.expected()>1000
                    || entry.expected()<entry.start() || entry.expected()-entry.start()>=8)
                throw new IllegalArgumentException();
            try (var session=TaskValueImport.sessions().openSession(false)) {
                var mapper=session.getMapper(TaskValueMapper.class);
                for (long page=entry.start();page<=entry.expected();page++) {
                    if (mapper.lockProject(entry.project(),entry.tenant())==null || mapper.blocked(entry))
                        throw new IllegalStateException();
                    var current=new TaskValueImport.Entry(entry.project(),entry.tenant(),entry.app(),0,0,
                            entry.cutoff(),page,"","","{}",entry.projection(),entry.mapping(),entry.source(),
                            entry.publication(),entry.inputDigest(),entry.action());
                    String payload=mapper.loadDelta(current);
                    if (payload==null) throw new IllegalStateException();
                    session.commit(true);
                    System.out.write(payload.getBytes(java.nio.charset.StandardCharsets.UTF_8));
                    System.out.write(10);
                }
            }
            System.out.flush();
        } catch (Exception failure) {
            System.err.println("TASK_IMPORT_REJECTED");
            System.exit(2);
        }
    }
}
