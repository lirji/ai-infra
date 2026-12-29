import ai.nexus.sdk.NexusClient;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.net.URI;

/** 与 Python、TypeScript 共用同一回环服务和输入。 */
public class SdkProbe {
    /** 每次调用输出单行结果，便于对照实际请求次数。 */
    public static void main(String[] args) throws Exception {
        var client=new NexusClient(URI.create(args[0]),1,"fixture");
        var cap=client.discover().path("data").path("data").get(0);
        for (var item:new ObjectMapper().readTree(System.in)) {
            String id=item.get("id").asText();
            var req=item.get("request");
            try {
                if (id.equals("lookup")) System.out.println(client.lookup("lost",null));
                else System.out.println(client.chat(cap,req,id,req.path("stream").asBoolean()?f->!id.equals("cancel"):null));
            } catch (IllegalArgumentException rejected) {
                System.out.println("{\"state\":\"INVALID\"}");
            }
        }
    }
}
