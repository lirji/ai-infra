import com.lrj.platform.gateway.*;
import com.lrj.platform.security.TenantContext;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.response.*;
import org.springframework.boot.context.properties.bind.Binder;
import org.springframework.boot.env.YamlPropertySourceLoader;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.core.io.FileSystemResource;
import java.util.*;
import java.util.concurrent.*;

/** 用服务自身的配置和 Spring 绑定创建客户端，不启动服务、不加载配置中心。 */
final class GptProfile {
    /** 检查项目、版本和实际返回。只打印合成请求号。 */
    public static void main(String[] args) throws Exception {
        TenantContext.set(new TenantContext.Tenant("nexus-gpt-test","synthetic",Set.of("chat")));
        try { run(args); }
        finally { TenantContext.clear(); }
    }

    private static void run(String[] args) throws Exception {
        var env = new StandardEnvironment();
        for (var source : new YamlPropertySourceLoader().load("service", new FileSystemResource(args[0]))) {
            env.getPropertySources().addLast(source);
        }
        var props = Binder.get(env).bind("platform.gateway", GatewayClientProperties.class).get();
        int project = Integer.parseInt(args[1]);
        String mode = args[2];
        if (!"gpt-4.1".equals(props.getNexusPinnedModel()) || !props.nexusEnabled()
                || !args[3].equals(props.chatBaseUrl()) || props.getNexusMaxOutput() != 48) {
            throw new IllegalStateException("文本服务未绑定隔离网关或 GPT 型号");
        }
        if (!args[4].isEmpty()) props.setModelName(env.getRequiredProperty(args[4]));
        var factory = new GatewayChatModelFactory(props, List.of(), () -> "nexus-gpt-test", Map::of);
        String prompt = "hello JSON";
        ChatResponse response;
        if ("stream".equals(mode)) {
            var done = new CompletableFuture<ChatResponse>();
            var chunks = new StringBuilder();
            factory.buildStreaming().chat(prompt, new StreamingChatResponseHandler() {
                public void onPartialResponse(String s) { chunks.append(s); }
                public void onCompleteResponse(ChatResponse result) { done.complete(result); }
                public void onError(Throwable error) { done.completeExceptionally(error); }
            });
            response = done.get(15, TimeUnit.SECONDS);
            if (!chunks.toString().equals(response.aiMessage().text())) throw new AssertionError("流式内容不完整");
        } else {
            var model = "json".equals(mode) ? factory.buildJsonMode() : factory.buildDeterministic();
            response = model.chat(UserMessage.from(prompt));
        }
        var receipt = Objects.requireNonNull(NexusReceipt.from(response));
        String expected = "json".equals(mode) ? "{\"answer\":\"OK\"}" : "你好，这里是NexusAI模拟引擎。消息已通过推理网关。";
        if (!"gpt-4.1".equals(receipt.deployment()) || receipt.project() != project
                || receipt.revision() != project + 100 || response.tokenUsage().totalTokenCount() <= 0
                || !expected.equals(response.aiMessage().text().replaceAll("\\s+", ""))) {
            throw new AssertionError("模型回执或回答错误");
        }
        System.out.println("RECEIPT " + receipt.request());
    }
}
