package ai.nexus;

import org.apache.ibatis.annotations.Mapper;

/** 仅供离线作业使用，锁与写入共用同一事务。 */
@Mapper
public interface TaskValueMapper {
    /** 同一查询快照校验附加授权及历史窗口，拒绝查询其他租户。 */
    String readValue(int project, String login, String app, long start, long end, String version);
    /** 按项目串行追加，校验归属，避免首次写入无行可锁。 */
    Integer lockProject(int project, String tenant);
    /** 校验重投时整个报告及作用域一致。 */
    Long replay(TaskValueImport.Entry entry);
    /** 只允许当前最新版本的后继进入窗口。 */
    int append(TaskValueImport.Entry entry);
}
