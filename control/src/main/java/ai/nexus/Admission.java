package ai.nexus;

import java.io.IOException;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import jakarta.servlet.*;
import jakarta.servlet.http.*;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

/** 管理查询在获取连接前有界排队，避免轮询占满连接池，给计量和撤权留出余量。 */
@Component
public class Admission extends OncePerRequestFilter {
    private final Semaphore reads=new Semaphore(6,true);
    @Override protected boolean shouldNotFilter(HttpServletRequest r){
        String path=r.getRequestURI();
        return !"GET".equals(r.getMethod())||!(path.startsWith("/admin/v1/projects/")||path.startsWith("/admin/v1/tenancy"));
    }
    @Override protected void doFilterInternal(HttpServletRequest request,HttpServletResponse response,FilterChain chain)
        throws ServletException,IOException {
        boolean accepted=false;
        try{accepted=reads.tryAcquire(500,TimeUnit.MILLISECONDS);}
        catch(InterruptedException ex){Thread.currentThread().interrupt();}
        if(!accepted){
            response.setHeader("Retry-After","1");
            response.setStatus(429);
            return;
        }
        try{chain.doFilter(request,response);}
        finally{reads.release();}
    }
}
