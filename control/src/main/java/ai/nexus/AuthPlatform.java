package ai.nexus;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.net.URI;
import java.net.http.*;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.Semaphore;
import org.springframework.security.oauth2.core.*;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.server.resource.InvalidBearerTokenException;

/** 仅用于回环试点。中央服务验证成员身份，本地仍独立决定项目权限。 */
final class AuthPlatform {
    static final String ISSUER = "http://localhost:18090";
    static final String UNAVAILABLE = "temporarily_unavailable";
    private static final String BASE = "http://127.0.0.1:18091";
    private static final ObjectMapper JSON = new ObjectMapper();
    private final HttpClient http = HttpClient.newBuilder()
            .connectTimeout(Duration.ofMillis(500)).followRedirects(HttpClient.Redirect.NEVER).build();
    private final Semaphore permits = new Semaphore(8);
    private final String tenant = UUID.fromString(setting("TENANT")).toString();
    private final String organization = setting("ORG");
    private final String credential = setting("SERVICE_TOKEN");

    /** 未知模式在启动时拒绝，避免配置错误隐式进入其他认证路径。 */
    static boolean pilot() {
        return switch (System.getenv().getOrDefault("NEXUS_OIDC_MODE", "oidc")) {
            case "oidc" -> false;
            case "auth-platform-pilot" -> true;
            default -> throw new IllegalStateException("未知企业登录模式");
        };
    }

    private static String setting(String key) {
        var value = System.getenv("NEXUS_AUTH_" + key);
        if (value == null || value.isBlank()) throw new IllegalStateException("缺少试点配置 " + key);
        return value;
    }

    AuthPlatform(String client, String audience) {
        if (!ISSUER.equals(Enterprise.issuer()) || !BASE.equals(setting("URL"))
                || !client.equals(audience) || !credential.matches("[A-Za-z0-9_-]{32,512}"))
            throw new IllegalStateException("试点签发方、服务地址、受众或服务凭据不符合隔离契约");
    }

    private static OAuth2AuthenticationException unavailable() {
        return new OAuth2AuthenticationException(new OAuth2Error(UNAVAILABLE));
    }

    /** 签名、签发方、过期时间及客户端已由资源服务器验证。仅向固定服务发送用户凭据。 */
    String verify(Jwt jwt) {
        if (!"access-token".equals(jwt.getClaimAsString("tokenType"))
                || !organization.equals(jwt.getClaimAsString("owner"))
                || jwt.getAudience().size() != 1 || jwt.getSubject().isBlank())
            throw new InvalidBearerTokenException("试点身份不匹配");
        return resolve(jwt.getTokenValue());
    }

    /** 每次重新解析主体与成员代际，停用后重新加入不能复用旧会话。 */
    String resolve(String token) {
        if (!permits.tryAcquire()) throw unavailable();
        try {
            var request = HttpRequest.newBuilder(URI.create(BASE + "/internal/governance/v1/context/resolve"))
                    .timeout(Duration.ofSeconds(3))
                    .header("Content-Type", "application/json")
                    .header("Authorization", "Bearer " + credential)
                    .header("X-User-Access-Token", token)
                    .POST(HttpRequest.BodyPublishers.ofString(JSON.writeValueAsString(Map.of("tenant_id", tenant))))
                    .build();
            var response = http.send(request, HttpResponse.BodyHandlers.ofByteArray());
            if (response.statusCode() == 401 || response.statusCode() == 403)
                throw new InvalidBearerTokenException("中央身份或成员资格无效");
            if (response.statusCode() != 200 || response.body().length > 16384) throw unavailable();
            JsonNode context = JSON.readTree(response.body());
            if (context == null || !tenant.equals(context.path("tenant_id").textValue())
                    || !"ai-infra".equals(context.path("application_id").textValue())
                    || !"isolated".equals(context.path("environment").textValue())
                    || !"ai-infra-control".equals(context.path("caller_service_id").textValue())
                    || !"HUMAN".equals(context.path("actor_type").textValue())
                    || !context.path("membership_generation").isIntegralNumber()
                    || context.path("membership_generation").asLong() < 1) throw unavailable();
            return UUID.fromString(context.path("principal_id").asText("")) + ":"
                    + UUID.fromString(context.path("membership_id").asText("")) + ":"
                    + context.path("membership_generation").asLong();
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw unavailable();
        } catch (IOException | IllegalArgumentException failure) {
            throw unavailable();
        } finally {
            permits.release();
        }
    }
}
