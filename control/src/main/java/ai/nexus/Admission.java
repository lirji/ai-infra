package ai.nexus;

import com.zaxxer.hikari.HikariDataSource;
import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import java.io.IOException;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.regex.Pattern;
import jakarta.servlet.*;
import jakarta.servlet.http.*;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

/** 管理读请求先排项目队列，再取全局名额。长报表不能占用心跳通道。 */
@Component
public class Admission extends OncePerRequestFilter {
    private static final Pattern PROJECT=Pattern.compile("^/admin/v1/projects/0*([0-9]{1,10})(?:/|$)");
    // 这两个传输入口由 ReportFacade 对类型化参数完成同一套准入，等待者不占数据库名额。
    private static final Pattern DASHBOARD=Pattern.compile("^/admin/v1/projects/[0-9]+(?:/ops/billing)?$");
    private final Semaphore reads,reports,pulses=new Semaphore(1,true);
    private final int perProject;
    private final ConcurrentHashMap<String,Lane> lanes=new ConcurrentHashMap<>();
    private final Counter rejected;
    private final Timer wait;

    /** 引用数只在同一项目的 compute 内修改，最后一个等待者退出时回收。 */
    private static final class Lane {
        final Semaphore slots;
        final Semaphore heavy;
        int users;
        Lane(int permits){
            slots=new Semaphore(permits,true);
            // 有多个项目名额时至少为短查询留一个。小连接池仍允许一条报表进入。
            heavy=new Semaphore(Math.max(1,permits-1),true);
        }
    }

    /** 预留写入及内部调用余量。极小测试池仍保留一个普通读取名额。 */
    public Admission(HikariDataSource pool,MeterRegistry meters){
        int budget=Math.max(1,Math.min(6,pool.getMaximumPoolSize()-2));
        reads=new Semaphore(budget,true);
        reports=new Semaphore(Math.max(1,budget/2),true);
        meters.gauge("nexus.admin.report.available",reports,Semaphore::availablePermits);
        perProject=Math.max(1,(budget+1)/2);
        rejected=meters.counter("nexus.admin.read.rejected");
        wait=meters.timer("nexus.admin.read.wait");
        meters.gauge("nexus.admin.read.available",reads,Semaphore::availablePermits);
    }
    @Override protected boolean shouldNotFilter(HttpServletRequest r){
        String path=r.getRequestURI();
        return !"GET".equals(r.getMethod())||DASHBOARD.matcher(path).matches()||!(path.startsWith("/admin/v1/projects/")||path.startsWith("/admin/v1/tenancy"));
    }
    @Override protected void doFilterInternal(HttpServletRequest request,HttpServletResponse response,FilterChain chain)
        throws ServletException,IOException {
        String path=request.getRequestURI();
        var match=PROJECT.matcher(path);
        boolean pulse=path.endsWith("/pulse");
        String project=!pulse && match.find()?match.group(1):null;
        boolean heavy=path.contains("/ops/billing")||path.endsWith("/governance/flow")||path.endsWith("/ops/quality");
        try(ConcurrentRequests.Lease lease=acquire(project,pulse,heavy)){
            if(lease==null){
                response.setHeader("Retry-After","1");
                response.setStatus(429);
                return;
            }
            chain.doFilter(request,response);
        }
    }

    /** 等待、超时和失败统一归还名额。领取后调用方必须在当前操作结束时关闭。 */
    ConcurrentRequests.Lease acquire(String project,boolean pulse,boolean heavy){
        Lane lane=project==null?null:lanes.compute(project,(id,current)->{
            if(current==null)current=new Lane(perProject);
            current.users++;
            return current;
        });
        Semaphore global=pulse?pulses:reads;
        boolean local=false,accepted=false,report=false,projectReport=false;
        long start=System.nanoTime();
        try{
            if(heavy && lane!=null)projectReport=lane.heavy.tryAcquire(remaining(start),TimeUnit.NANOSECONDS);
            if(heavy && (lane==null||projectReport))report=reports.tryAcquire(remaining(start),TimeUnit.NANOSECONDS);
            if((!heavy||report)&&lane!=null)local=lane.slots.tryAcquire(remaining(start),TimeUnit.NANOSECONDS);
            if((!heavy||report)&&(lane==null||local))accepted=global.tryAcquire(remaining(start),TimeUnit.NANOSECONDS);
        }catch(InterruptedException ex){
            Thread.currentThread().interrupt();
        }
        wait.record(System.nanoTime()-start,TimeUnit.NANOSECONDS);
        boolean releaseLocal=local,releaseReport=report,releaseProjectReport=projectReport;
        ConcurrentRequests.Lease release=()->{
            if(releaseLocal)lane.slots.release();
            if(releaseReport)reports.release();
            if(releaseProjectReport)lane.heavy.release();
            if(lane!=null)lanes.compute(project,(id,current)->--current.users==0?null:current);
        };
        if(!accepted){
            release.close();
            rejected.increment();
            return null;
        }
        return ()->{global.release();release.close();};
    }

    private static long remaining(long start){
        return Math.max(0,TimeUnit.MILLISECONDS.toNanos(500)-(System.nanoTime()-start));
    }
}
