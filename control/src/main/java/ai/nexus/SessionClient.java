package ai.nexus;

import java.util.Objects;
import jakarta.servlet.http.HttpServletRequest;

/** 会话与审计共享的粗粒度客户端信息，不保存浏览器原始请求头。 */
public record SessionClient(String ip,String device,String browser) {
    /** 只保存粗粒度环境。接入端不使用可伪造的转发地址来做账号保护。 */
    static SessionClient from(HttpServletRequest req){
        String agent=Objects.toString(req.getHeader("User-Agent"),"");
        String browser=agent.contains("Edg/")?"Edge":agent.contains("Firefox/")?"Firefox":
            agent.contains("Chrome/")?"Chrome":agent.contains("Safari/")?"Safari":"其他";
        String device=agent.contains("Android")?"Android":agent.contains("iPhone")||agent.contains("iPad")?"iOS":
            agent.contains("Windows")?"Windows":agent.contains("Macintosh")?"macOS":agent.contains("Linux")?"Linux":"其他";
        return new SessionClient(req.getRemoteAddr(),device,browser);
    }
}
