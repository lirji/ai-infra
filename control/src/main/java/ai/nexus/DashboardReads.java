package ai.nexus;

import io.micrometer.core.instrument.MeterRegistry;
import java.time.Duration;
import java.util.Map;
import java.util.function.Supplier;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

/** 只合并同时到达的相同登录名、项目与固定视图。鉴权和取数前关闭入口，不保存完成后的结果。 */
@Component
final class DashboardReads {
    enum View { HOME, BILLING, INDIVIDUAL }
    private record Key(String login,int project,View view) {}
    // 短时合并同一用户的并发首页读取，减少重复占用项目名额。窗口在授权和查询之前关闭。
    private static final Duration HOME_WINDOW=Duration.ofMillis(4);
    private static final Duration BILLING_WINDOW=Duration.ofMillis(6);
    private final ConcurrentRequests<Key,byte[]> requests;
    private final com.fasterxml.jackson.databind.ObjectWriter writer;
    private final Admission admission;

    DashboardReads(Admission admission,MeterRegistry meters,com.fasterxml.jackson.databind.ObjectMapper json){
        writer=json.writer();
        this.admission=admission;
        requests=new ConcurrentRequests<>(meters.counter("nexus.dashboard.coalesced")::increment,DashboardReads::overload);
    }

    /** 会话过滤器仍逐请求核对绑定。仅使用本地项目角色的固定视图可以共用随后开始的一次授权快照。 */
    byte[] read(String login,int project,View view,Supplier<Map<String,Object>> load){
        if(view==View.INDIVIDUAL){
            try(var lease=admission.acquire(Integer.toString(project),false,false)){
                if(lease==null)throw overload();
                return encode(load.get());
            }
        }
        return requests.read(new Key(login,project,view),view==View.BILLING?BILLING_WINDOW:HOME_WINDOW,
            ()->admission.acquire(Integer.toString(project),false,view==View.BILLING),()->encode(load.get()));
    }

    /** 使用框架配置的日期和精度。响应字节只在同次请求中复用，每个连接保留自己的认证头。 */
    byte[] encode(Map<String,Object> fields){
        try{
            return writer.writeValueAsBytes(fields);
        }catch(com.fasterxml.jackson.core.JsonProcessingException invalid){
            throw new IllegalStateException("报表编码失败",invalid);
        }
    }

    private static ResponseStatusException overload(){
        return new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS){
            @Override public HttpHeaders getHeaders(){
                HttpHeaders headers=new HttpHeaders();
                headers.set(HttpHeaders.RETRY_AFTER,"1");
                return headers;
            }
        };
    }
}
