package ai.nexus;

import com.zaxxer.hikari.HikariConfig;
import com.zaxxer.hikari.HikariDataSource;
import java.util.Map;
import org.apache.ibatis.session.SqlSessionFactory;
import org.springframework.stereotype.Component;
import org.springframework.dao.DataAccessResourceFailureException;

/** 心跳单独保留一个直连名额，仅业务池排队时使用；角色和版本仍从主库同一语句读取。 */
@Component
public final class PulseReader implements AutoCloseable {
    private final HikariDataSource main,reserve;
    private final SqlSessionFactory factory;
    private final TenantMapper tenants;

    public PulseReader(HikariDataSource main,SqlSessionFactory factory,TenantMapper tenants){
        this.main=main;
        this.factory=factory;
        this.tenants=tenants;
        HikariConfig cfg=new HikariConfig();
        main.copyStateTo(cfg);
        cfg.setPoolName("nexus-pulse");
        cfg.setMaximumPoolSize(1);
        cfg.setMinimumIdle(1);
        cfg.setConnectionTimeout(650);
        cfg.setInitializationFailTimeout(-1);
        reserve=new HikariDataSource(cfg);
    }

    /** 普通请求继续使用现有池，饱和时分流，避免重复执行失败的授权查询。 */
    public Map<String,Object> read(String login,int p,boolean live){
        var pool=main.getHikariPoolMXBean();
        if(pool==null || (pool.getThreadsAwaitingConnection()==0 && pool.getIdleConnections()>0))
            return tenants.pulse(login,p,live);
        try(var connection=reserve.getConnection();var session=independent(connection)){
            return session.getMapper(TenantMapper.class).pulse(login,p,live);
        }catch(java.sql.SQLException|org.apache.ibatis.exceptions.PersistenceException e){
            throw new DataAccessResourceFailureException("心跳保留连接不可用",e);
        }
    }

    /** Spring 管理的事务工厂不接受外部连接。专用连接仅运行一次已注册的只读 Mapper。 */
    private org.apache.ibatis.session.SqlSession independent(java.sql.Connection connection){
        var config=factory.getConfiguration();
        var tx=new org.apache.ibatis.transaction.jdbc.JdbcTransaction(connection);
        return new org.apache.ibatis.session.defaults.DefaultSqlSession(config,config.newExecutor(tx),true);
    }
    /** 服务退出时释放专用连接。 */
    @Override public void close(){reserve.close();}
}
