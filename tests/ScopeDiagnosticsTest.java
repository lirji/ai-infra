package ai.nexus;

import com.lrj.authz.protocol.CentralAccessDtos.Check;
import com.lrj.authz.sdk.CentralAccessClient;
import com.lrj.authz.sdk.CentralAccessException;
import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.time.Duration;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;

/** 隔离随机回环端口，直接校验发布包中的 SDK，不复用实际的身份服务和凭据。 */
public final class ScopeDiagnosticsTest {
    private static void verify(CentralAccessClient client, AuthFailure expected){
        var check=new Check(UUID.randomUUID().toString(),1L,UUID.randomUUID().toString(),
                            "ai-infra.project.monitor","ai_infra_project");
        try{
            client.scopePlan("fixture",check);
            throw new AssertionError("异常响应意外放行");
        }catch(CentralAccessException failure){
            assert failure.status()==503 && failure.getCause()==null;
            assert AuthFailure.classify(failure)==expected : AuthFailure.classify(failure);
            assert !failure.toString().contains("private");
        }
    }

    public static void main(String[] args) throws Exception {
        var requests=new AtomicInteger();
        var server=HttpServer.create(new InetSocketAddress("127.0.0.1",0),0);
        server.createContext("/",exchange->{
            try(exchange){
                int index=requests.incrementAndGet();
                if(index==3){
                    try{Thread.sleep(1300);}
                    catch(InterruptedException interrupted){Thread.currentThread().interrupt();}
                }
                exchange.getResponseHeaders().add("Content-Type","application/json");
                exchange.sendResponseHeaders(index==1?503:200,0);
                exchange.getResponseBody().write("private".getBytes(java.nio.charset.StandardCharsets.UTF_8));
            }
        });
        var client=new CentralAccessClient("http://127.0.0.1:"+server.getAddress().getPort(),
            UUID.randomUUID().toString(),"ai-infra","isolated",Duration.ofMillis(300),Duration.ofMillis(1000));
        server.start();
        try{
            verify(client,AuthFailure.DEPENDENCY);
            verify(client,AuthFailure.RESPONSE);
            verify(client,AuthFailure.TIMEOUT);
            assert requests.get()==3;
        }finally{server.stop(0);}
        verify(client,AuthFailure.CONNECTION);
        System.out.println("PASS packaged SDK, response, timeout, refused connection, upstream and no retry");
    }
}
