"""仅使用随机回环沙箱和合成内容，验证协议、能力绑定与失败路径。"""
import base64
import http.client
import json
import pathlib
import sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/"scripts"))
from sandbox import sandbox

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

if __name__=="__main__":
    with sandbox() as (port,_):verify(port)
