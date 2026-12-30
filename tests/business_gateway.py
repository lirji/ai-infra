"""仅使用随机回环沙箱和合成内容，验证协议、能力绑定与失败路径。"""
import base64
import http.client
import json
import pathlib
import sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/"scripts"))
from sandbox import sandbox,chat_body

def verify(port):
    def send(path, data, status=200, name=None, content_type="application/json", **extra):
        conn=http.client.HTTPConnection("127.0.0.1",port,timeout=6)
        key="test-"+name if name else "test"
        body=data if isinstance(data,bytes) else json.dumps(data).encode()
        headers={"Authorization":"Bearer "+key,"Content-Type":content_type,**extra}
        conn.request("POST","/v1/"+path,body,headers)
        r=conn.getresponse()
        raw=r.read()
        conn.close()
        assert r.status==status,(path,r.status,raw[:200])
        assert r.getheader("X-Request-Id")
        if status==200:assert r.getheader("X-Route-Revision")=="1"
        return raw if r.getheader("Content-Type")=="audio/wav" else json.loads(raw)

    def capabilities(key,status=200,**extra):
        conn=http.client.HTTPConnection("127.0.0.1",port,timeout=6)
        conn.request("GET","/v1/capabilities",headers={"Authorization":"Bearer "+key,**extra})
        res=conn.getresponse()
        raw=res.read()
        conn.close()
        assert res.status==status,(res.status,raw[:100])
        return json.loads(raw)
    capabilities("invalid",401)
    capabilities("test",403,**{"X-Expected-Project":"99"})
    info=capabilities("test")
    assert info["revision"]==1 and info["data"][0]["protocolVersion"]==1 and info["data"][0]["maxOutputTokens"]==2048
    assert info["data"][0]["maxUserBytes"]==128 and "mock" not in str(info)
    assert capabilities("test-asr-default")["data"]==[dict(id="asr-default",task="asr",maxBodyBytes=8388608,stream=False,tools=False)]

    # user 以 UTF-8 字节计数，不能截断后合并两个不同用户。
    simple=dict(model="nexus-chat",messages=[dict(role="user",content="hello")])
    cap=info["data"][0]
    assert json.loads(chat_body(dict(simple,user="研"*42+"ab"),cap))["user"]=="研"*42+"ab"
    for extra in (dict(user="研"*43),dict(max_tokens=2049),dict(max_tokens=1,max_completion_tokens=1)):
        try:chat_body(dict(simple,**extra),cap)
        except ValueError:pass
        else:raise AssertionError("客户端错误放行")
    for char,n in (("a",128),("研",42),("🚀",32)):
        send("chat/completions",dict(simple,user=char*n))
        send("chat/completions",dict(simple,user=char*(n+1)),400)
    send("chat/completions",dict(simple,user="研"*42+"ab",max_tokens=2048))
    send("chat/completions",dict(simple,max_tokens=2049),400)

    def task(model,path,**params):
        return send(path,dict(model=model,**params),name=model)
    vectors=task("embedding-default","embeddings",input=["a","b"],dimensions=6)
    assert len(vectors["data"])==2 and len(vectors["data"][1]["embedding"])==6
    assert task("rerank-default","reranks",documents=["ok","bad"],query="ok",top_n=1)["results"][0]["index"]==0
    send("embeddings",dict(model="embedding-default",input=["secret"]),400)
    send("embeddings",dict(model="embedding-default",input=["secret"]),403,"embedding-default",**{"X-Expected-Project":"1"})
    img="data:image/png;base64,"+base64.b64encode(b"\x89PNG\r\n\x1a\n").decode()
    msg=dict(role="user",content=[dict(type="text",text="describe"),dict(type="image_url",image_url=dict(url=img))])
    assert task("vision-default","chat/completions",messages=[msg])["choices"]
    msg["content"][1]["image_url"]["url"]="https://example.invalid/image"
    send("chat/completions",dict(model="vision-default",messages=[msg]),400,"vision-default")
    wav=task("tts-default","audio/speech",voice="sample",input="test",response_format="wav")
    assert wav.startswith(b"RIFF")
    form=b'--b\r\nContent-Disposition: form-data; name="model"\r\n\r\nasr-default\r\n--b\r\nContent-Disposition: form-data; name="file"; filename="voice.wav"\r\n\r\n'+wav+b'\r\n--b--\r\n'
    assert send("audio/transcriptions",form,200,"asr-default","multipart/form-data; boundary=b")["text"]
    body=dict(model="chat-default",temperature=0,top_p=0.9,user="test",messages=[dict(role="user",content="!tool")],tools=[dict(type="function",function=dict(name="order_query",parameters={"type":"object"}))])
    for name in ("gpt-4.1","gpt-4.1-mini"):
        denied=send("chat/completions",dict(body,model=name),403)
        assert denied["error"]["code"]=="model_binding_mismatch"
    idem={"Idempotency-Key":"business-a"}
    call=send("chat/completions",body,**idem)["choices"][0]["message"]
    assert call["tool_calls"][0]["function"]["name"]=="order_query"
    assert send("chat/completions",body,409,**idem)["error"]["code"]=="duplicate_request"
    assert send("chat/completions",dict(body,temperature=1),409,**idem)["error"]["code"]=="idempotency_conflict"
    body["messages"].extend([call,dict(role="tool",tool_call_id="order_1",content="ok")])
    assert send("chat/completions",body)["choices"][0]["finish_reason"]=="stop"
    print("PASS embeddings, rerank, vision, speech, transcription, tools, idempotency, isolation")

def verify_replay_gateway():
    """单仓 CI 也验证 GPT 请求在内存中处理，错配在产生计费回执前拒绝。"""
    receipts = []
    with sandbox(receipts=receipts) as (port, _):
        def chat(project, model, status):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            guide = '<source id="nexus-customer-source.md#0">退款时限是11天。</source>'
            body = dict(model=model, max_tokens=128, messages=[
                dict(role="system", content=guide), dict(role="user", content="退款时限？")])
            headers = {"Authorization": "Bearer test-oracle", "X-Expected-Project": str(project),
                       "Content-Type": "application/json"}
            conn.request("POST", "/v1/chat/completions", json.dumps(body), headers)
            response = conn.getresponse()
            data = json.load(response)
            conn.close()
            assert response.status == status, response.status
            return data, response.getheader("X-Request-Id")

        assert chat(12, "gpt-4.1", 403)[0]["error"]["code"] == "scope_denied"
        assert chat(11, "gpt-4.1-mini", 403)[0]["error"]["code"] == "model_binding_mismatch"
        answer, request = chat(11, "gpt-4.1", 200)
        assert answer["choices"][0]["message"]["content"] == "11天 [doc=nexus-customer-source.md#0]"
    row, = receipts
    assert (row["id"], row["project"], row["revision"], row["outcome"]) == (request, 11, 2, "SUCCEEDED")
    assert row["input_tokens"] + row["output_tokens"] == answer["usage"]["total_tokens"]
    print("PASS 离线 GPT 协议、合成知识引用、独立终态回执与跨项目拒绝")


def verify_profiles():
    """单仓 CI 也逐应用核对错误身份、错误型号与正确版本，拒绝的流量不能打到模拟上游。"""
    from business_profiles import ROLES
    from mock import stats
    with sandbox(profiles=True) as (port, _):
        before = stats["calls"]
        for project, (_, role, _, _) in enumerate(ROLES, 21):
            for expected, model, status in ((project + 1, "gpt-4.1", 403),
                                            (project, "gpt-4.1-mini", 403),
                                            (project, "gpt-4.1", 200)):
                headers = {"Authorization": "Bearer test-" + role, "X-Expected-Project": str(expected),
                           "Content-Type": "application/json"}
                body = dict(model=model, max_tokens=48, messages=[dict(role="user", content="hello")])
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=6)
                try:
                    conn.request("POST", "/v1/chat/completions", json.dumps(body), headers)
                    response = conn.getresponse()
                    data = json.load(response)
                    assert response.status == status, (role, response.status)
                    if status == 200:
                        assert data["usage"]["total_tokens"] > 0
                        assert response.getheader("X-Route-Revision") == str(project + 100)
                        assert response.getheader("X-Nexus-Project") == str(project)
                    else:
                        code = "scope_denied" if expected != project else "model_binding_mismatch"
                        assert data["error"]["code"] == code
                finally:
                    conn.close()
        assert stats["calls"] - before == len(ROLES) == 7
    print("PASS 七组 GPT 项目、版本和拒绝路径")


if __name__=="__main__":
    verify_profiles()
    verify_replay_gateway()
    with sandbox() as (port,_):verify(port)
