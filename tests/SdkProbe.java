import ai.nexus.sdk.NexusClient;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.net.URI;

/** 与 Python、TypeScript 共用同一回环服务和输入。 */
public class SdkProbe {
    /** 每次调用输出单行结果，便于对照实际请求次数。 */
    public static void main(String[] args) throws Exception {
        var client=new NexusClient(URI.create(args[0]),1,"fixture");
        var cap=client.discover().path("data").path("data").get(0);
        var json=new ObjectMapper();
        var bundle=json.readTree(System.in);
        var inputs=bundle.get("inputs");
        for (var pair:bundle.get("compatibility")) {
            var fixtures=java.util.List.of(inputs.get(0).get("request"));
            String state=pair.get(1).asText();
            if (!NexusClient.checkMigration(cap,pair.get(0),fixtures).equals(state)
                    || !NexusClient.checkMigration(pair.get(0),cap,fixtures).equals(state.equals("COMPATIBLE")?state:"UNVERIFIED"))
                throw new AssertionError(state);
        }
        var rate=json.createObjectNode().put("revision","a").put("input",1000001).put("output",500000);
        var target=((com.fasterxml.jackson.databind.node.ObjectNode)cap).deepCopy().put("maxUserBytes",127);
        if (!NexusClient.estimate(1,1,rate,3).path("nanoUsd").asText().equals("5")
                || !NexusClient.checkMigration(cap,target,java.util.List.of(inputs.get(0).get("request"))).equals("BLOCKED"))
            throw new AssertionError();
        for (var item:inputs) {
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
