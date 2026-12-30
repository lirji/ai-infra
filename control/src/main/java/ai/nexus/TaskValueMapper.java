package ai.nexus;

import org.apache.ibatis.annotations.Mapper;

/** 仅供离线作业使用，锁与写入共用同一事务。 */
@Mapper
public interface TaskValueMapper {
    record Work(TaskValueImport.Entry entry,long part,String lease,boolean finish) {}
    /** 检查当前租约，结束时原子核销。 */
    boolean checkWork(Work work);
    /** 任务与步骤共享分页范围，原始主体由登录态注入。 */
    record Page(int project,String login,String app,String task,String state,String id,String run,String cursor,int limit,Long from,Long to) {}
    /** 按首屏的修订水位读取任务。 */
    String taskPage(Page query);
    /** 按原始执行顺序读取冻结的步骤页。 */
    String stepPage(Page query);
    /** 创建当前事务独占的有界投影输入表。 */
    void createInput();
    /** 逐工单写入临时表，工单键不得重复。 */
    int addInput(String row);
    /** 已登记任务只接受同一作用域和创建时刻。 */
    int identities(TaskValueImport.Entry entry);
    /** 跨创建窗口锁定相同请求的唯一归属。 */
    int bindRequests(TaskValueImport.Entry entry);
    /** 独立送达票据跨窗口不可换绑。 */
    int bindDelivery(TaskValueImport.Entry entry);
    /** 登记共享费用池版本、逐工单分摊和窗口依据。 */
    boolean savePools(TaskValueImport.Entry entry);
    /** 复核本窗分配、历史原件摘要和跨窗守恒上界。 */
    boolean verifiedPools(TaskValueImport.Entry entry);
    /** 保存任务投影。 */
    int timelines(TaskValueImport.Entry entry);
    /** 校验同号事件在后续导出中不可变。 */
    int events(TaskValueImport.Entry entry);
    /** 核对受影响行数，避免冲突被静默跳过。 */
    int eventCount(TaskValueImport.Entry entry);
    /** 查询当前应用可见的最近任务或指定任务。 */
    String tasks(int project, String login, String app, String task, String state, String id, int limit);
    /** 同一查询快照校验附加授权及历史窗口，拒绝查询其他租户。 */
    String readValue(int project, String login, String app, long start, long end, String version);
    /** 按项目串行追加，校验归属，避免首次写入无行可锁。 */
    Integer lockProject(int project, String tenant);
    /** 永久阻断在重投路径同样生效。 */
    boolean blocked(TaskValueImport.Entry entry);
    /** 查询连续页数，失权或清单冲突返回空。 */
    String progress(TaskValueImport.Entry entry);
    /** 仅指定代际要求在验收时持久化事件指纹。 */
    boolean stageRequired(TaskValueImport.Entry entry);
    /** 校验流序号和工单归属后写入原页指纹。 */
    int stageEvents(TaskValueImport.Entry entry);
    /** 验证整窗投影包含且只包含已登记事件。 */
    boolean matchesStaged(TaskValueImport.Entry entry);
    /** 计算开始前读取当前生效模式和代际。 */
    String route(TaskValueImport.Entry entry);
    /** 在业务提交事务内核对切换代际。 */
    boolean currentRoute(TaskValueImport.Entry entry);
    /** 仅在独立原件与已发布记录均核验后登记对照结果。 */
    int compareProjection(TaskValueImport.Entry entry,int drift);
    /** 按独立清单固化一页步骤变更。 */
    int saveDelta(TaskValueImport.Entry entry);
    /** 仅供内部管道按原清单和范围获取受限变更。 */
    String loadDelta(TaskValueImport.Entry entry);
    /** 登记单页原始凭据。 */
    int stage(TaskValueImport.Entry entry);
    /** 核实全部页已按独立清单验收。 */
    boolean sealedPages(TaskValueImport.Entry entry);
    /** 保留首次发布的修订与内容校验。 */
    int seal(TaskValueImport.Entry entry);
    /** 恢复前核验指纹、归属和原始修订。 */
    int verified(TaskValueImport.Entry entry);
    /** 按同一版本比对重算结果。 */
    int differences(TaskValueImport.Entry entry);
    /** 修复已缺失或与原件不符的时间线。 */
    int restore(TaskValueImport.Entry entry);
    /** 恢复只写本地审计。 */
    int auditRepair(TaskValueImport.Entry entry,int affected);
    /** 首次发布才写通知。 */
    int publishNotice(TaskValueImport.Entry entry);
    /** 已登记流的应用不得绕过水位。 */
    boolean registered(TaskValueImport.Entry entry);
    /** 重投核对原始字节摘要。 */
    boolean receipted(TaskValueImport.Entry entry);
    /** 按代际和位点比较并推进。 */
    int advance(TaskValueImport.Entry entry);
    /** 回执与时间线一并提交。 */
    int receipt(TaskValueImport.Entry entry);
    /** 校验重投时整个报告及作用域一致。 */
    Long replay(TaskValueImport.Entry entry);
    /** 只允许当前最新版本的后继进入窗口。 */
    int append(TaskValueImport.Entry entry);
}
