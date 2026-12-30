package ai.nexus.sdk;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.function.Predicate;

/** 后端聊天客户端。凭据只发往配置的源，禁止跟随重定向和业务层自动重试。 */
public final class NexusClient {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Set<String> PARAMS = Set.of("model","user","stream","max_tokens","messages",
            "tools","response_format","stream_options");
    private final URI origin;
    private final int project;
    private final String key;

    /** 只允许 HTTPS 或隔离的回环测试环境。 */
    public NexusClient(URI origin, int project, String key) {
        if (origin.getHost()==null || origin.getUserInfo()!=null || !origin.getPath().isEmpty()
                || origin.getQuery()!=null || origin.getFragment()!=null || project<1 || key.isBlank()
                || !("https".equals(origin.getScheme()) || ("http".equals(origin.getScheme()) && "127.0.0.1".equals(origin.getHost()))))
            throw new IllegalArgumentException("CONFIG");
        this.origin=origin;
        this.project=project;
        this.key=key;
    }

    /** 缺字段或类型错误时不能靠 Jackson 默认转换推断兼容。 */
    private static boolean known(JsonNode cap) {
        for (String field:List.of("maxBodyBytes","maxUserBytes","maxOutputTokens")) {
            var limit=cap.path(field);
            if (!limit.isIntegralNumber() || !limit.canConvertToInt() || limit.intValue()<1) return false;
        }
        return cap.path("id").isTextual() && !cap.path("id").asText().isEmpty()
                && cap.path("task").isTextual() && !cap.path("task").asText().isEmpty()
                && cap.path("tools").isBoolean() && cap.path("stream").isBoolean();
    }

    /** 对即将送出的 UTF-8 正文校验能力、上限及工具调用配对。 */
    public static byte[] validate(JsonNode cap, JsonNode req) throws IOException {
        var version=cap.path("protocolVersion");
        if (!known(cap) || cap.has("protocolVersion") &&
                (!version.isIntegralNumber() || !version.canConvertToInt() || version.intValue()!=1))
            throw new IllegalArgumentException("CAPABILITY");
        req.fieldNames().forEachRemaining(k -> {
            if (!PARAMS.contains(k)) throw new IllegalArgumentException("UNSUPPORTED");
        });
        JsonNode max=req.get("max_tokens");
        int n=max==null?128:max.isIntegralNumber() && max.canConvertToInt()?max.intValue():-1;
        if (!"chat".equals(cap.path("task").asText()) || !req.path("model").isTextual()
                || !req.path("model").equals(cap.path("id")) || n<1 || n>cap.path("maxOutputTokens").asInt()
                || req.has("user") && !req.get("user").isTextual()
                || req.path("user").asText("").getBytes(StandardCharsets.UTF_8).length>Math.min(128,cap.path("maxUserBytes").asInt())
                || req.has("stream") && !req.get("stream").isBoolean()
                || req.path("stream").asBoolean() && !cap.path("stream").asBoolean()
                || req.has("stream_options") && (!req.path("stream").asBoolean() || req.path("stream_options").size()!=1
                    || !req.path("stream_options").path("include_usage").asBoolean())
                || req.has("tools") && (!cap.path("tools").asBoolean() || !req.path("tools").isArray() || req.path("tools").isEmpty())
                || !req.path("messages").isArray() || req.path("messages").isEmpty())
            throw new IllegalArgumentException("UNSUPPORTED");
        var pending=new HashSet<String>();
        for (var msg:req.path("messages")) {
            String role=msg.path("role").asText();
            if ("tool".equals(role)) {
                if (!pending.remove(msg.path("tool_call_id").asText())) throw new IllegalArgumentException("ORPHAN_TOOL");
            } else if (!pending.isEmpty()) throw new IllegalArgumentException("MISSING_TOOL");
            else if (msg.has("tool_calls")) {
                if (!"assistant".equals(role) || !cap.path("tools").asBoolean()) throw new IllegalArgumentException("TOOLS");
                for (var call:msg.get("tool_calls"))
                    if (call.path("id").asText().isBlank() || !pending.add(call.get("id").asText()))
                        throw new IllegalArgumentException("TOOL_CALLS");
            }
        }
        byte[] body=JSON.writeValueAsBytes(req);
        if (!pending.isEmpty() || body.length>cap.path("maxBodyBytes").asInt()) throw new IllegalArgumentException("BODY");
        return body;
    }

    /** 每次重新读取部署能力。 */
    public ObjectNode discover() { return send("capabilities",null,null,null); }

    /** 返回计量状态，不补造响应正文。 */
    public ObjectNode lookup(String operation,String id) {
        if (operation==null || id!=null && !id.matches("[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}"))
            throw new IllegalArgumentException("REQUEST_ID");
        return send("requests/"+(id==null?"by-key":id),operation,null,null);
    }

    /** 流回调返回 false 主动取消。中断后一律保留原操作号查单。 */
    public ObjectNode chat(JsonNode cap, JsonNode req, String operation, Predicate<JsonNode> receive) throws IOException {
        if (operation==null || req.path("stream").asBoolean()!=(receive!=null))
            throw new IllegalArgumentException("OPERATION_OR_RECEIVER");
        return send("chat/completions",operation,validate(cap,req),receive);
    }

    private ObjectNode send(String path,String operation,byte[] body,Predicate<JsonNode> receive) {
        if (operation!=null && !operation.matches("[a-zA-Z0-9._:-]{1,128}")) throw new IllegalArgumentException("OPERATION");
        var result=JSON.createObjectNode().put("state","PENDING");
        HttpURLConnection c=null;
        try {
            c=(HttpURLConnection)origin.resolve("/v1/"+path).toURL().openConnection();
            c.setInstanceFollowRedirects(false);
            c.setConnectTimeout(5000);
            c.setReadTimeout(20000);
            c.setRequestProperty("Authorization","Bearer "+key);
            c.setRequestProperty("X-Expected-Project",Integer.toString(project));
            if (operation!=null) c.setRequestProperty("Idempotency-Key",operation);
            if (body!=null) {
                c.setRequestProperty("Content-Type","application/json");
                c.setDoOutput(true);
                c.setFixedLengthStreamingMode(body.length);
                try (var out=c.getOutputStream()) { out.write(body); }
            }
            int status=c.getResponseCode();
            String original=c.getHeaderField("X-Original-Request-Id");
            result.put("status",status).put("requestId",original==null?c.getHeaderField("X-Request-Id"):original)
                    .put("model",c.getHeaderField("X-Nexus-Model")).put("revision",c.getHeaderField("X-Route-Revision"));
            if (status!=200) return result.put("state",status==409 || status==404 || status>=500?"PENDING":"REJECTED");
            try (var input=new BufferedInputStream(c.getInputStream())) {
                if (receive==null) {
                    byte[] bytes=input.readNBytes(8388609);
                    if (bytes.length>8388608) return result;
                    var data=JSON.readTree(bytes);
                    if (data==null || !data.isObject()) return result;
                    result.set("data",data);
                    String state=path.startsWith("requests/")?data.path("status").asText(""):"RECEIVED";
                    return result.put("state",Set.of("","UNKNOWN","UNCONFIRMED").contains(state)?"PENDING":state);
                }
                var line=new ByteArrayOutputStream();
                for (int size=0; size<8388608; size++) {
                    int b=input.read();
                    if (b<0 || line.size()>1048576) break;
                    if (b!=10) { line.write(b); continue; }
                    String text=line.toString(StandardCharsets.UTF_8);
                    line.reset();
                    if (!text.startsWith("data:")) continue;
                    String payload=text.substring(5).strip();
                    if (payload.equals("[DONE]")) return result.put("state","RECEIVED");
                    var frame=JSON.readTree(payload);
                    if (frame==null || frame.has("error")) break;
                    if (frame.hasNonNull("usage")) result.set("usage",frame.get("usage"));
                    if (!receive.test(frame)) return result.put("state","CANCELED");
                }
            }
        } catch (IOException unavailable) {
            return result;
        } finally {
            if (c!=null) c.disconnect();
        }
        return result;
    }

    /** 按每百万 Token 纳美元单价计算含附加费的估算上界，避免乘法溢出。 */
    public static ObjectNode estimate(long tokens,long outputLimit,JsonNode rate,long extraNano) {
        if (rate==null) return JSON.createObjectNode().put("state","UNKNOWN");
        if (rate.path("revision").asText("").isBlank() || tokens<0 || outputLimit<0 || extraNano<0)
            throw new IllegalArgumentException("RATE");
        for (String k:List.of("input","output"))
            if (!rate.path(k).isIntegralNumber() || rate.get(k).bigIntegerValue().signum()<0)
                throw new IllegalArgumentException("RATE");
        var value=rate.get("input").bigIntegerValue().multiply(java.math.BigInteger.valueOf(tokens))
                .add(rate.get("output").bigIntegerValue().multiply(java.math.BigInteger.valueOf(outputLimit)))
                .add(java.math.BigInteger.valueOf(999999)).divide(java.math.BigInteger.valueOf(1000000))
                .add(java.math.BigInteger.valueOf(extraNano));
        return JSON.createObjectNode().put("state","ESTIMATED").put("revision",rate.get("revision").asText())
                .put("nanoUsd",value.toString());
    }

    /** 旧部署无有效对照时不能认定兼容。 */
    public static String checkMigration(JsonNode before,JsonNode after,List<JsonNode> fixtures) {
        if (before==null || after==null || fixtures.isEmpty() || !known(before) || !known(after)
                || !before.path("protocolVersion").isIntegralNumber() || !after.path("protocolVersion").isIntegralNumber()) return "UNVERIFIED";
        try {
            for (var req:fixtures) validate(before,req);
        } catch (IOException | IllegalArgumentException bad) { return "UNVERIFIED"; }
        try {
            for (var req:fixtures) validate(after,req);
        } catch (IOException | IllegalArgumentException bad) { return "BLOCKED"; }
        return "COMPATIBLE";
    }
}
