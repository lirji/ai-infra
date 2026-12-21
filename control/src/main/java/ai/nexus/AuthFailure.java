package ai.nexus;

import java.net.*;
import java.net.http.HttpTimeoutException;
import java.util.concurrent.TimeoutException;
import io.micrometer.core.instrument.MeterRegistry;

/** 只保留固定原因码。禁止把网络地址、令牌、响应或原始异常传出认证边界。 */
public enum AuthFailure {
    CONNECTION("connection"), TIMEOUT("timeout"), RESPONSE("response"), DEPENDENCY("dependency"),
    CAPACITY("capacity"), INTERRUPTED("interrupted");

    final String code;
    AuthFailure(String code){this.code=code;}

    /** 不替换 SDK 的异常类型和消息，仅附加无堆栈的枚举标记。 */
    public <T extends RuntimeException> T mark(T original){
        original.addSuppressed(new Marker(this));
        return original;
    }

    private static final class Marker extends RuntimeException {
        final AuthFailure reason;
        Marker(AuthFailure reason){super(reason.code,null,false,false);this.reason=reason;}
    }

    /** 在异常被 SDK 脱敏前分类。遍历有上限，未知原因归为依赖故障。 */
    public static AuthFailure classify(Throwable error){
        for(int i=0;i<8 && error!=null;i++,error=error.getCause()){
            for(var tag:error.getSuppressed())if(tag instanceof Marker marker)return marker.reason;
            if(error instanceof TimeoutException || error instanceof HttpTimeoutException ||
               error instanceof SocketTimeoutException)return TIMEOUT;
            if(error instanceof ConnectException || error instanceof UnknownHostException ||
               error instanceof NoRouteToHostException || error instanceof SocketException)return CONNECTION;
            if(error instanceof com.fasterxml.jackson.core.JsonProcessingException ||
               error instanceof IllegalArgumentException)return RESPONSE;
            if(error instanceof InterruptedException)return INTERRUPTED;
        }
        return DEPENDENCY;
    }

    void record(MeterRegistry meters,String stage){
        meters.counter("nexus.auth.failures","stage",stage,"reason",code).increment();
    }
}
