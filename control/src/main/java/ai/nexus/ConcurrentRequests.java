package ai.nexus;

import java.time.Duration;
import java.util.concurrent.*;
import java.util.concurrent.locks.LockSupport;
import java.util.function.Supplier;

/** 只登记仍可加入的请求，不缓存响应。等待者不借数据库连接，也不继承其他线程的事务或安全上下文。 */
final class ConcurrentRequests<K,T> {
    interface Lease extends AutoCloseable {
        @Override void close();
    }

    private final ConcurrentMap<K,CompletableFuture<T>> pending=new ConcurrentHashMap<>();
    private final Runnable joined;
    private final Supplier<RuntimeException> overloaded;

    ConcurrentRequests(Runnable joined,Supplier<RuntimeException> overloaded){
        this.joined=joined;
        this.overloaded=overloaded;
    }

    /** 所有读取都在关闭入口后才发起。即使前一条查询仍在等待数据库，后来的访问必须重新查库。 */
    T read(K key,Duration window,Supplier<? extends Lease> acquire,Supplier<T> load){
        return execute(key,window,acquire,load,true);
    }

    /** 仅用于所有字段相同且具有数据库幂等语义的写操作，事务代理返回前不确认任何等待者。 */
    T idempotent(K key,Supplier<T> commit){
        return execute(key,Duration.ZERO,null,commit,false);
    }

    private T execute(K key,Duration window,Supplier<? extends Lease> acquire,Supplier<T> action,boolean read){
        var current=new CompletableFuture<T>();
        long start=System.nanoTime();
        var previous=pending.putIfAbsent(key,current);
        if(previous!=null){
            joined.run();
            return await(previous);
        }
        try(Lease lease=acquire==null?null:acquire.get()){
            if(acquire!=null && lease==null)throw overloaded.get();
            long delay=window.toNanos()-(System.nanoTime()-start);
            if(delay>0)LockSupport.parkNanos(delay);
            if(Thread.currentThread().isInterrupted())throw overloaded.get();
            if(read)pending.remove(key,current);
            T result=action.get();
            current.complete(result);
            return result;
        }catch(RuntimeException|Error failure){
            current.completeExceptionally(failure);
            throw failure;
        }finally{
            pending.remove(key,current);
        }
    }

    private T await(CompletableFuture<T> previous){
        try{
            return previous.get(2,TimeUnit.SECONDS);
        }catch(InterruptedException interrupted){
            Thread.currentThread().interrupt();
            throw overloaded.get();
        }catch(TimeoutException timeout){
            throw overloaded.get();
        }catch(ExecutionException failed){
            if(failed.getCause() instanceof RuntimeException cause)throw cause;
            throw new IllegalStateException("合并请求未完成",failed.getCause());
        }
    }
}
