package ai.nexus;

import java.time.Duration;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;

/** 用闩锁确定并发边界。晚到的查询不能读旧结果，重复写入必须等待提交或同时收到失败。 */
final class ConcurrentRequestsTest {
    private static void until(CountDownLatch latch){
        try{
            if(!latch.await(5,TimeUnit.SECONDS))throw new AssertionError("未到达预期同步点");
        }catch(InterruptedException failure){
            Thread.currentThread().interrupt();
            throw new AssertionError(failure);
        }
    }

    public static void main(String[] args)throws Exception{
        try(var workers=Executors.newFixedThreadPool(4)){
            var started=new CountDownLatch(1);
            var firstJoined=new CountDownLatch(1);
            var selected=new CountDownLatch(1);
            var release=new CountDownLatch(1);
            var reads=new ConcurrentRequests<String,Integer>(firstJoined::countDown,IllegalStateException::new);
            var first=workers.submit(()->reads.read("one",Duration.ZERO,()->{
                started.countDown();
                until(firstJoined);
                return ()->{};
            },()->{
                selected.countDown();
                until(release);
                return 1;
            }));
            until(started);
            var follower=workers.submit(()->reads.read("one",Duration.ZERO,null,()->-1));
            until(selected);
            try{
                assert !follower.isDone();
                assert reads.read("one",Duration.ZERO,null,()->2)==2;
                assert reads.read("other",Duration.ZERO,null,()->3)==3;
            }finally{
                release.countDown();
            }
            assert first.get()==1 && follower.get()==1;
            try{
                reads.read("bad",Duration.ZERO,()->null,()->0);
                throw new AssertionError("排队超时后仍然成功");
            }catch(IllegalStateException expected){
                assert reads.read("bad",Duration.ZERO,null,()->4)==4;
            }
            for(boolean fail:new boolean[]{true,false}){
                var writesStarted=new CountDownLatch(1);
                var joined=new CountDownLatch(1);
                var writes=new ConcurrentRequests<String,Integer>(joined::countDown,IllegalStateException::new);
                var calls=new AtomicInteger();
                var leader=workers.submit(()->writes.idempotent("charge",()->{
                    writesStarted.countDown();
                    until(joined);
                    calls.incrementAndGet();
                    if(fail)throw new IllegalArgumentException("提交失败");
                    return 1;
                }));
                until(writesStarted);
                var repeated=workers.submit(()->writes.idempotent("charge",calls::incrementAndGet));
                for(Future<Integer> reply:java.util.List.of(leader,repeated)){
                    try{
                        assert reply.get()==1 && !fail;
                    }catch(ExecutionException failure){
                        assert fail && failure.getCause() instanceof IllegalArgumentException;
                    }
                }
                assert calls.get()==1;
                assert writes.idempotent("charge",calls::incrementAndGet)==2;
            }
        }
        System.out.println("PASS coalescing boundaries, failure propagation, independent contexts and no completed cache");
    }
}
