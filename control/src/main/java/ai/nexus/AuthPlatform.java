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

/** 本机服务和隔离中央认证使用不同的固定端点。中央服务验证成员身份，本地仍独立决定项目权限。 */
final class AuthPlatform {
    static final String ISSUER = local() ? "http://127.0.0.1:18190" : "http://localhost:18090";
    static final String UNAVAILABLE = "temporarily_unavailable";
    static final String BASE = local() ? "http://127.0.0.1:18191" : "http://127.0.0.1:18091";
    static final String ENVIRONMENT = local() ? "local" : "isolated";

    /** 日常环境只接受 Casdoor 用户和独立应急管理员。 */
    static boolean local(){return "auth-platform-local".equals(System.getenv("NEXUS_OIDC_MODE"));}
    private static final ObjectMapper JSON = new ObjectMapper();
    private final HttpClient http = HttpClient.newBuilder()
            .connectTimeout(Duration.ofMillis(500)).followRedirects(HttpClient.Redirect.NEVER).build();
    private final Semaphore waiting=new Semaphore(8);

    /** 本机多个标签页短时排队，队列满或超时仍拒绝，不复用旧授权结果。 */
    private boolean acquire(){
        if(permits.tryAcquire())return true;
        if(!AuthPlatform.local() || !waiting.tryAcquire())return false;
        try{return permits.tryAcquire(400,java.util.concurrent.TimeUnit.MILLISECONDS);}
        catch(InterruptedException interrupted){Thread.currentThread().interrupt();return false;}
        finally{waiting.release();}
    }

    private final Semaphore permits = new Semaphore(8);
    private final String tenant = UUID.fromString(setting("TENANT")).toString();
    private final String organization = setting("ORG");
    private final String credential = setting("SERVICE_TOKEN");

    /** 未知模式在启动时拒绝，避免配置错误隐式进入其他认证路径。 */
    static boolean enabled() {
        return switch (System.getenv().getOrDefault("NEXUS_OIDC_MODE", "oidc")) {
            case "oidc" -> false;
            case "auth-platform-local", "auth-platform-pilot" -> true;
            default -> throw new IllegalStateException("未知企业登录模式");
        };
    }

    private static String setting(String key) {
        var value = System.getenv("NEXUS_AUTH_" + key);
        if (value == null || value.isBlank()) throw new IllegalStateException("缺少中央认证配置 " + key);
        return value;
    }

    private final io.micrometer.core.instrument.MeterRegistry meters;

    private final io.micrometer.observation.ObservationRegistry observations;

    AuthPlatform(String client,String audience,io.micrometer.core.instrument.MeterRegistry meters,
                 io.micrometer.observation.ObservationRegistry observations){
        this.observations=observations;
        this.meters=meters;
        if (!ISSUER.equals(Enterprise.issuer()) || !BASE.equals(setting("URL"))
                || (local() && (!"nexus-console".equals(client) || !"nexus".equals(organization)))
                || !client.equals(audience) || !credential.matches("[A-Za-z0-9_-]{32,512}"))
            throw new IllegalStateException("中央认证签发方、服务地址、受众或服务凭据不符合隔离契约");
    }

    private OAuth2AuthenticationException unavailable(AuthFailure reason) {
        reason.record(meters,"context");
        return reason.mark(new OAuth2AuthenticationException(new OAuth2Error(UNAVAILABLE)));
    }

    /** 签名、签发方、过期时间及客户端已由资源服务器验证。仅向固定服务发送用户凭据。 */
    String verify(Jwt jwt) {
        if (!"access-token".equals(jwt.getClaimAsString("tokenType"))
                || !organization.equals(jwt.getClaimAsString("owner"))
                || jwt.getAudience().size() != 1 || jwt.getSubject().isBlank())
            throw new InvalidBearerTokenException("中央认证身份不匹配");
        return resolve(jwt.getTokenValue());
    }

    /** 仅本机只读解析遇到明确的网关或依赖故障时重试一次，两个请求共享三秒预算。 */
    static HttpResponse<byte[]> context(HttpClient client,HttpRequest request) throws IOException,InterruptedException {
        long deadline=System.nanoTime()+request.timeout().orElseThrow().toNanos();
        var first=client.send(request,HttpResponse.BodyHandlers.ofByteArray());
        if(!local() || !Set.of(502,503,504).contains(first.statusCode()) || first.headers().firstValue("Retry-After").isPresent())
            return first;
        if(deadline-System.nanoTime()<600_000_000L)return first;
        Thread.sleep(java.util.concurrent.ThreadLocalRandom.current().nextInt(150,350));
        long remaining=deadline-System.nanoTime();
        if(remaining<200_000_000L)return first;
        var retry=HttpRequest.newBuilder(request,(key,value)->true).timeout(Duration.ofNanos(remaining)).build();
        return client.send(retry,HttpResponse.BodyHandlers.ofByteArray());
    }

    /** 每次重新解析主体与成员代际，停用后重新加入不能复用旧会话。 */
    String resolve(String token) {
        var span=io.micrometer.observation.Observation.createNotStarted("nexus.auth.context",observations).start();
        String outcome="failure";
        try(var scope=span.openScope()){
            String member=resolveMember(token);
            outcome="success";
            return member;
        }catch(InvalidBearerTokenException denied){
            outcome="denied";
            throw denied;
        }catch(OAuth2AuthenticationException unavailable){
            outcome=AuthFailure.classify(unavailable).code;
            throw unavailable;
        }finally{
            // 只记录固定结果，不把 JWT、中央响应和异常消息交给追踪后端。
            span.lowCardinalityKeyValue("outcome",outcome).stop();
        }
    }

    private String resolveMember(String token){
        if (!acquire()) throw unavailable(AuthFailure.CAPACITY);
        try {
            var request = HttpRequest.newBuilder(URI.create(BASE + "/internal/governance/v1/context/resolve"))
                    .timeout(Duration.ofSeconds(3))
                    .header("Content-Type", "application/json")
                    .header("Authorization", "Bearer " + credential)
                    .header("X-User-Access-Token", token)
                    .POST(HttpRequest.BodyPublishers.ofString(JSON.writeValueAsString(Map.of("tenant_id", tenant))))
                    .build();
            var response = context(http,request);
            if (response.statusCode() == 401 || response.statusCode() == 403)
                throw new InvalidBearerTokenException("中央身份或成员资格无效");
            if(response.statusCode()!=200)throw unavailable(AuthFailure.DEPENDENCY);
            if(response.body().length>16384)throw unavailable(AuthFailure.RESPONSE);
            JsonNode context = JSON.readTree(response.body());
            if (context == null || !tenant.equals(context.path("tenant_id").textValue())
                    || !"ai-infra".equals(context.path("application_id").textValue())
                    || !ENVIRONMENT.equals(context.path("environment").textValue())
                    || !"ai-infra-control".equals(context.path("caller_service_id").textValue())
                    || !"HUMAN".equals(context.path("actor_type").textValue())
                    || !context.path("membership_generation").isIntegralNumber()
                    || context.path("membership_generation").asLong() < 1) throw unavailable(AuthFailure.RESPONSE);
            return UUID.fromString(context.path("principal_id").asText("")) + ":"
                    + UUID.fromString(context.path("membership_id").asText("")) + ":"
                    + context.path("membership_generation").asLong();
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw unavailable(AuthFailure.INTERRUPTED);
        } catch (IOException | IllegalArgumentException failure) {
            throw unavailable(AuthFailure.classify(failure));
        } finally {
            permits.release();
        }
    }
}
