import {localEndpoint} from "./endpoints";
const root=localEndpoint("20")+"/v1";

// 下载物只读取调用方进程的凭据，不内嵌登录态；查询回执和提交复用同一个业务幂等键。
export const clients={
 "nexus_client.mjs":`async function send(key, text) {
  const {NEXUS_KEY: secret, NEXUS_PROJECT: project} = process.env;
  if (!secret || !project || !key) throw new Error("Missing settings");
  const query = text === undefined;
  const res = await fetch("${root}" + (query ? "/requests/by-key" : "/chat/completions"), {
    method: query ? "GET" : "POST", redirect:"error", signal:AbortSignal.timeout(query ? 10000 : 35000),
    headers: {"Content-Type":"application/json", "Authorization":"Bearer "+secret,
      "X-Expected-Project":project,"Idempotency-Key":key},
    body: query ? undefined : JSON.stringify({model:"nexus-chat",messages:[{role:"user",content:text}],max_tokens:128})
  });
  if (!res.ok) throw new Error("HTTP "+res.status);
  return await res.json();
}
export const chat = (text,key) => send(key,text);
export const status = key => send(key);
`,
 "nexus_client.go":`package nexus

import (
 "bytes"
 "encoding/json"
 "errors"
 "net/http"
 "os"
 "time"
)

func Chat(text, key string) (map[string]any, error) { return send(key, &text) }
func Status(key string) (map[string]any, error) { return send(key, nil) }

func send(key string, text *string) (map[string]any, error) {
 secret,project:=os.Getenv("NEXUS_KEY"),os.Getenv("NEXUS_PROJECT")
 if secret=="" || project=="" || key=="" { return nil,errors.New("missing settings") }
 method,path:="GET","/requests/by-key"
 var buf bytes.Buffer
 if text!=nil {
  method,path="POST","/chat/completions"
  if err:=json.NewEncoder(&buf).Encode(map[string]any{"model":"nexus-chat","max_tokens":128,
   "messages":[]map[string]string{{"role":"user","content":*text}}});err!=nil{return nil,err}
 }
 req,err:=http.NewRequest(method,"${root}"+path,&buf)
 if err!=nil{return nil,err}
 req.Header.Set("Authorization","Bearer "+secret)
 req.Header.Set("X-Expected-Project",project)
 req.Header.Set("Idempotency-Key",key)
 req.Header.Set("Content-Type","application/json")
 req.GetBody=nil
 client:=http.Client{Timeout:35*time.Second,CheckRedirect:func(*http.Request,[]*http.Request)error{return http.ErrUseLastResponse}}
 res,err:=client.Do(req)
 if err!=nil{return nil,err}
 defer res.Body.Close()
 if res.StatusCode/100!=2{return nil,errors.New(res.Status)}
 var out map[string]any
 err=json.NewDecoder(res.Body).Decode(&out)
 return out,err
}
`,
 "NexusClient.java":`import java.net.URI;
import java.net.http.*;
import java.time.Duration;
import java.util.*;
import com.fasterxml.jackson.databind.ObjectMapper;

/** 依赖 Jackson Databind。提交超时后使用相同的业务键查询回执。 */
public final class NexusClient {
 private static final HttpClient CLIENT=HttpClient.newHttpClient();
 private static final ObjectMapper JSON=new ObjectMapper();
 public static String chat(String text,String key) throws Exception {return send(key,Objects.requireNonNull(text));}
 public static String status(String key) throws Exception {return send(key,null);}
 private static String send(String key,String text) throws Exception {
  String secret=System.getenv("NEXUS_KEY"),project=System.getenv("NEXUS_PROJECT");
  if(secret==null||secret.isBlank()||project==null||project.isBlank()||key.isBlank())
   throw new IllegalArgumentException("Missing settings");
  var req=HttpRequest.newBuilder(URI.create("${root}"+(text==null?"/requests/by-key":"/chat/completions")))
   .timeout(Duration.ofSeconds(35)).header("Authorization","Bearer "+secret)
   .header("Content-Type","application/json").header("X-Expected-Project",project).header("Idempotency-Key",key);
  if(text!=null)req.POST(HttpRequest.BodyPublishers.ofString(JSON.writeValueAsString(
   Map.of("model","nexus-chat","messages",List.of(Map.of("role","user","content",text)),"max_tokens",128))));
  var res=CLIENT.send(req.build(),HttpResponse.BodyHandlers.ofString());
  if(res.statusCode()/100!=2)throw new java.io.IOException("HTTP "+res.statusCode());
  return res.body();
 }
}
`
};
