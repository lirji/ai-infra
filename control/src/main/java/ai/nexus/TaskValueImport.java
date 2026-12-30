package ai.nexus;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.*;
import java.io.InputStream;
import org.apache.ibatis.builder.xml.XMLMapperBuilder;
import org.apache.ibatis.mapping.Environment;
import org.apache.ibatis.session.*;
import org.apache.ibatis.transaction.jdbc.JdbcTransactionFactory;
import org.postgresql.ds.PGSimpleDataSource;

/** 独立受限作业入口。只接收同机复算程序通过私有管道传入的汇总，不启动 Web 服务。 */
public final class TaskValueImport {
    record Entry(int project, String tenant, String app, long start, long end, long cutoff,
                 long expected, String version, String windowVersion, String report,
                 String projection, String mapping, String source, String publication, String inputDigest, String action) {}

    /** 固定连接到已迁移的本地库，凭据只通过作业环境注入。 */
    static SqlSessionFactory sessions() throws Exception {
        var ds = new PGSimpleDataSource();
        ds.setServerNames(new String[]{"127.0.0.1"});
        ds.setPortNumbers(new int[]{Integer.parseInt(System.getenv("TASK_DB_PORT"))});
        ds.setUser(System.getenv("TASK_DB_USER"));
        ds.setDatabaseName(System.getenv("TASK_DB_NAME"));
        ds.setPassword(System.getenv("TASK_DB_PASSWORD"));
        ds.setConnectTimeout(5);
        ds.setSocketTimeout(15);
        var cfg = new Configuration(new Environment("offline", new JdbcTransactionFactory(), ds));
        String path = "mapper/TaskValueMapper.xml";
        try (InputStream xml = TaskValueImport.class.getClassLoader().getResourceAsStream(path)) {
            new XMLMapperBuilder(xml, cfg, path, cfg.getSqlFragments()).parse();
        }
        return new SqlSessionFactoryBuilder().build(cfg);
    }

    /** 用相同的来源、输入和操作在开工及提交前分别向数据库核验租约。 */
    private static void work(TaskValueMapper mapper, Entry e, long part, boolean finish) {
        if (!mapper.checkWork(new TaskValueMapper.Work(e,part,System.getenv("TASK_WORK_LEASE"),finish)))
            throw new IllegalStateException("调度票据失效");
    }

    /** 只接受明确匹配的项目、窗口与版本。异常关闭会话回滚，提交回执丢失可按原版本查验。 */
    static String save(SqlSessionFactory sessions, Entry e, TaskProjectionFrames frames) throws Exception {
        var json = new ObjectMapper().enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
                .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
        var report = json.readTree(e.report());
        String schema=json.readTree(e.publication()).path("schema").asText();
        if (frames!=null && !"task-publication/4".equals(schema)) throw new IllegalArgumentException();
        boolean paged=java.util.Set.of("task-publication/2","task-publication/3","task-publication/4").contains(schema);
        if ("STAGE".equals(e.action()) || "PROGRESS".equals(e.action()) || "ROUTE".equals(e.action())) {
            if (!paged) throw new IllegalArgumentException("缺少分页登记");
            try (var session=sessions.openSession(false)) {
                var mapper=session.getMapper(TaskValueMapper.class);
                if (mapper.lockProject(e.project(),e.tenant())==null || mapper.blocked(e))
                    throw new IllegalStateException("来源停用");
                if ("ROUTE".equals(e.action())) {
                    String route=mapper.route(e);
                    if (route==null) throw new IllegalStateException("无可用计算路径");
                    return route;
                }
                if ("PROGRESS".equals(e.action())) {
                    String received=mapper.progress(e);
                    if (received==null) throw new IllegalStateException("不可用的来源代际");
                    return received;
                }
                long page=report.path("number").asLong();
                work(mapper,e,page,false);
                if (mapper.stage(e)!=1) throw new IllegalStateException("页拒绝");
                if (mapper.stageRequired(e) && (!report.path("events").isArray()
                        || mapper.stageEvents(e)!=report.path("rows").asInt(-1)))
                    throw new IllegalStateException("页内指纹或连续性冲突");
                if ("task-publication/4".equals(schema) && mapper.saveDelta(e)!=1)
                    throw new IllegalStateException("增量不一致");
                work(mapper,e,page,true);
                session.commit();
                return report.path("number").asText();
            }
        }
        if (!"task-value-report/1".equals(report.path("schema").textValue())
                || !e.version().equals(report.path("version").textValue())
                || !e.windowVersion().equals(report.path("windowVersion").textValue())
                || !java.util.Set.of("HOLD","REVIEW").contains(report.path("decision").textValue())
                || !e.app().matches("[a-zA-Z0-9_.:-]{1,128}") || e.expected()<0)
            throw new IllegalArgumentException("汇总格式异常");
        // 在取项目锁前核对管道中应绑定的总数，冲突时整窗回滚。
        try (var session = sessions.openSession(false)) {
            var mapper = session.getMapper(TaskValueMapper.class);
            if (paged) work(mapper,e,e.expected(),false);
            int requests = 0;
            if (frames!=null) {
                requests=frames.load(mapper,json,report.path("counts").path("tasks").asInt());
            } else {
                for (var task : json.readTree(e.projection())) {
                    if (!task.path("requests").isArray()) throw new IllegalArgumentException("缺少请求清单");
                    requests = Math.addExact(requests,task.path("requests").size());
                }
            }
            if (mapper.lockProject(e.project(), e.tenant()) == null) throw new IllegalStateException("项目归属异常");
            if (mapper.blocked(e)) throw new IllegalStateException("任务来源停用");
            boolean comparing="COMPARE".equals(e.action());
            if (comparing && !"task-publication/4".equals(schema)) throw new IllegalArgumentException();
            if ("task-publication/4".equals(schema) && ("APPEND".equals(e.action()) || comparing)
                    && !mapper.currentRoute(e)) throw new IllegalStateException("计算路径已变化");
            boolean sequenced=!"{}".equals(e.publication());
            if (!sequenced && mapper.registered(e)) throw new IllegalStateException("来源只接受有序封包");
            Long revision = mapper.replay(e);
            if (revision!=null && sequenced && !mapper.receipted(e)) throw new IllegalStateException("批次摘要冲突");
            if (paged && (!mapper.sealedPages(e) || (mapper.stageRequired(e) && !mapper.matchesStaged(e)))) throw new IllegalStateException("分页未封口");
            boolean pooled=report.path("economics").has("poolCount");
            if (pooled && revision!=null && !mapper.verifiedPools(e))
                throw new IllegalStateException("费用池分摊依据异常");
            if (!"APPEND".equals(e.action())) {
                if (!paged || revision==null || !java.util.Set.of("CHECK","REBUILD","COMPARE").contains(e.action()))
                    throw new IllegalArgumentException("仅核对已发布的分页窗口");
                int count=report.path("counts").path("tasks").asInt();
                if (count<1 || mapper.verified(e)!=count) throw new IllegalStateException("原始事实不一致");
                int drift=mapper.differences(e);
                if (comparing) {
                    if (mapper.compareProjection(e,drift)!=1) throw new IllegalStateException("历史比对摘要冲突");
                }
                if (drift>0 && "REBUILD".equals(e.action())) {
                    // 不推进来源和计费版本，保留原始排序，复核失败则整个版本回滚。
                    if (mapper.restore(e)!=drift || mapper.differences(e)!=0 || mapper.auditRepair(e,drift)!=1)
                        throw new IllegalStateException("重建核对失败");
                }
                work(mapper,e,e.expected(),true);
                session.commit();
                return Integer.toString(drift);
            }
            if (revision != null) {
                if (paged) {
                    work(mapper,e,e.expected(),true);
                    session.commit();
                }
                return revision.toString();
            }
            // 任何后续行冲突均回滚本次水位。已提交的历史批次在推进水位前返回原回执。
            if (sequenced && mapper.advance(e)!=1) throw new IllegalStateException("来源水位冲突");
            if (mapper.append(e) != 1) throw new IllegalStateException("窗口版本冲突");
            int count = report.path("counts").path("tasks").asInt();
            if (count<1 || count>500 || mapper.identities(e)!=count || mapper.timelines(e)!=count)
                throw new IllegalStateException("任务归属冲突");
            if (pooled && (!mapper.savePools(e) || !mapper.verifiedPools(e)))
                throw new IllegalStateException("费用池分配冲突");
            if (mapper.bindRequests(e)!=requests) throw new IllegalStateException("请求归属冲突");
            if (paged && mapper.bindDelivery(e)!=report.path("counts").path("aiOnly").asInt())
                throw new IllegalStateException("送达归属冲突");
            if (mapper.events(e)!=mapper.eventCount(e)) throw new IllegalStateException("事件重投冲突");
            if (sequenced && mapper.receipt(e)!=1) throw new IllegalStateException("批次号冲突");
            if (paged && (mapper.seal(e)!=count || mapper.publishNotice(e)!=1))
                throw new IllegalStateException("投影封口失败");
            if (paged) work(mapper,e,e.expected(),true);
            session.commit();
            return Long.toString(e.expected()+1);
        }
    }

    /** 连接中断或事务结束异常不能据此认定回滚，必须按原号查证。 */
    private static String failureCode(Exception failure) {
        Throwable cause=failure;
        for(int depth=0;depth<12 && cause!=null;depth++,cause=cause.getCause()){
            if(cause instanceof java.sql.SQLException sql){
                String state=sql.getSQLState();
                if(state==null) return "TASK_DB_UNKNOWN";
                if(state.startsWith("23")) return "TASK_DB_CONSTRAINT";
                if(state.startsWith("08")) return "TASK_DB_UNKNOWN";
                return switch(state){
                    case "57014" -> "TASK_DB_CANCELED";
                    case "55P03" -> "TASK_DB_LOCK";
                    case "40P01","40001" -> "TASK_DB_CONCURRENCY";
                    default -> "TASK_DB_FAILED";
                };
            }
        }
        return failure instanceof IllegalStateException ? "TASK_IMPORT_REJECTED" : "TASK_VALUE_IMPORT_FAILED";
    }

    /** 仅接收同机管道输入，禁止大包及重复字段。 */
    static Entry input() throws Exception {
        byte[] data = System.in.readNBytes(33554433);
        if (data.length > 33554432) throw new IllegalArgumentException();
        return decode(data);
    }

    /** 普通调用和分帧头部共用严格字段检查。 */
    static Entry decode(byte[] data) throws Exception {
        return new ObjectMapper().enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
                .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS,
                        DeserializationFeature.FAIL_ON_MISSING_CREATOR_PROPERTIES,
                        DeserializationFeature.FAIL_ON_NULL_CREATOR_PROPERTIES)
                .readValue(data, Entry.class);
    }

    /** 只输出受限回执或固定错误码，不回显 SQL、业务字段与账号。 */
    public static void main(String[] args) {
        try {
            var frames=args.length==1 && "--frames".equals(args[0]) ? new TaskProjectionFrames() : null;
            Entry entry=frames==null ? input() : frames.header();
            System.out.println(save(sessions(),entry,frames));
        } catch (Exception failed) {
            System.err.println(failureCode(failed));
            System.exit(2);
        }
    }
}
