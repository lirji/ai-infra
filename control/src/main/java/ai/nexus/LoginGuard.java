package ai.nexus;

import java.io.IOException;
import java.util.Base64;
import jakarta.servlet.*;
import jakarta.servlet.http.*;
import org.springframework.web.filter.OncePerRequestFilter;
import org.springframework.transaction.support.TransactionTemplate;
import static ai.nexus.SessionStore.WORKSPACE;

/** 在密码认证前检查应急入口，所有副本共用失败窗口。只记录类别，不保存请求头或任意输入的账号。 */
final class LoginGuard extends OncePerRequestFilter {
    private final AccountMapper accounts;
    private final TransactionTemplate transactions;
    LoginGuard(AccountMapper accounts,TransactionTemplate transactions){
        this.accounts=accounts;
        this.transactions=transactions;
    }

    private boolean emergency(String header){
        if(!header.regionMatches(true,0,"Basic ",0,6))return false;
        try{
            byte[] raw=Base64.getDecoder().decode(header.substring(6).strip());
            int i=0;
            for(byte b:"admin:".getBytes(java.nio.charset.StandardCharsets.US_ASCII))
                if(i>=raw.length || raw[i++]!=b)return false;
            return true;
        }catch(IllegalArgumentException invalid){return false;}
    }

    /** 仅统计认证拒绝，权限不足、服务故障和失效的旧会话不增加密码失败次数。 */
    @Override protected void doFilterInternal(HttpServletRequest req,HttpServletResponse res,FilterChain chain)
            throws IOException,ServletException {
        String header=req.getHeader("Authorization");
        String path=req.getRequestURI();
        if(header==null || !path.startsWith("/admin/v1/") || header.startsWith("Nexus ")){
            chain.doFilter(req,res);
            return;
        }
        boolean admin=emergency(header);
        boolean login=ConsoleSessions.PATH.equals(path) || "/admin/v1/identity".equals(path);
        if(admin && accounts.locked(WORKSPACE)){
            res.setHeader("Retry-After","900");
            res.setStatus(429);
            return;
        }
        chain.doFilter(req,res);
        if(res.getStatus()==401 && (admin || login)){
            transactions.executeWithoutResult(status->{
                boolean warning=admin && accounts.failed(WORKSPACE)>=5;
                accounts.rejected(WORKSPACE,admin?"admin":"",warning?"LOCKED":
                        header.regionMatches(true,0,"Basic ",0,6)?"PASSWORD":"IDENTITY",SessionClient.from(req),warning);
            });
        }else if(ConsoleSessions.PATH.equals(path) && res.getStatus()==403){
            accounts.rejected(WORKSPACE,req.getRemoteUser()==null?"":req.getRemoteUser(),"DENIED",SessionClient.from(req),false);
        }
    }
}
