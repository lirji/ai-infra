package ai.nexus;

import com.zaxxer.hikari.HikariDataSource;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import java.util.concurrent.*;

/** 占满一个项目的短读后，排队重报表不得扣减共享容量。 */
final class AdmissionTest {
    public static void main(String[] args)throws Exception{
        var meters=new SimpleMeterRegistry();
        try(var pool=new HikariDataSource();
            var workers=Executors.newVirtualThreadPerTaskExecutor()){
            pool.setMaximumPoolSize(8);
            var admission=new Admission(pool,meters);
            var waiting=meters.get("nexus.admin.read.waiting").gauge();
            var reports=meters.get("nexus.admin.report.available").gauge();
            try(var a=admission.acquire("1",false,false);var b=admission.acquire("1",false,false);
                var c=admission.acquire("1",false,false)){
                var blocked=workers.submit(()->admission.acquire("1",false,true));
                long end=System.nanoTime()+TimeUnit.MILLISECONDS.toNanos(350);
                while(waiting.value()==0 && System.nanoTime()<end)Thread.sleep(1);
                assert waiting.value()==1 && reports.value()==3;
                try(var cold=admission.acquire("2",false,true);var pulse=admission.acquire(null,true,false)){
                    assert cold!=null && pulse!=null && reports.value()==2;
                }
                assert blocked.get(2,TimeUnit.SECONDS)==null;
                assert meters.get("nexus.admin.refused").tag("reason","deadline").counter().count()==1;
                // 固定三条执行位再填满 64 个等待位，第 65 个必须同步拒绝并且不泄漏引用。
                var queued=new java.util.ArrayList<Future<ConcurrentRequests.Lease>>();
                for(int i=0;i<64;i++)queued.add(workers.submit(()->admission.acquire("1",false,false)));
                end=System.nanoTime()+TimeUnit.MILLISECONDS.toNanos(400);
                while(waiting.value()<64 && System.nanoTime()<end)Thread.sleep(1);
                assert waiting.value()==64;
                assert admission.acquire("1",false,false)==null;
                assert meters.get("nexus.admin.refused").tag("reason","queue").counter().count()==1;
                for(var task:queued)assert task.get(2,TimeUnit.SECONDS)==null;
                Thread.currentThread().interrupt();
                assert admission.acquire("1",false,true)==null && Thread.interrupted();
            }
            assert reports.value()==3 && waiting.value()==0;
            assert meters.get("nexus.admin.read.available").gauge().value()==6;
            System.out.println("PASS project fairness, interrupt, timeout, pulse and recovery");
        }
    }
}
