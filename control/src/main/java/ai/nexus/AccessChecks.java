package ai.nexus;

import java.security.MessageDigest;
import static java.nio.charset.StandardCharsets.UTF_8;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

/** 统一请求校验与服务身份检查，不在错误信息中包含请求内容。 */
final class AccessChecks {
    private AccessChecks(){}
    static final String RECORD_CONFLICT="record_conflict";

    static void require(boolean ok,HttpStatus code) {
        if (!ok) throw new ResponseStatusException(code);
    }
    static void service(String value) {
        require(MessageDigest.isEqual(value.getBytes(UTF_8),System.getenv("CONTROL_SERVICE_TOKEN").getBytes(UTF_8)),HttpStatus.FORBIDDEN);
    }
}
