"""使用本机已安装的 qwen3:8b 验证真实流式请求。不会下载权重或调用云渠道。"""
from check import *
import subprocess,socket,shutil
from pathlib import Path
def admin_call(path="",body=None):
    return manage(path,body,p=1,user="admin")
def synced():
    p=admin_call()["policy"]
    return p["version"]==p["ack"]
def run():
    assert admin_call()["enabled"]=="ollama"
    assert admin_call()["history"][0]["provider"]=="mock"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",19111))
    child_env={k:os.environ[k] for k in ["PATH","HOME","TMPDIR"] if k in os.environ}
    child_env.update(OLLAMA_HOST="127.0.0.1:19111",OLLAMA_NO_CLOUD="1",OLLAMA_NUM_PARALLEL="1",OLLAMA_CONTEXT_LENGTH="2048",OLLAMA_KEEP_ALIVE="90s")
    with open(".local/ollama.log","ab") as dest:
        engine=subprocess.Popen(["ollama","serve"],env=child_env,stdout=dest,stderr=dest)
    item=None
    original=admin_call()["history"][0]
    try:
        base="http://127.0.0.1:19111/api/"
        for _ in range(100):
            try:models=call(base+"tags")["models"];break
            except OSError:time.sleep(.2)
        model=next(x for x in models if x["model"]=="qwen3:8b")
        print("local artifact",model["digest"],model["details"]["quantization_level"])
        warm=url.Request(base+"generate",json.dumps(dict(model=model["model"],prompt="",stream=False)).encode(),{"Content-Type":"application/json"})
        with url.urlopen(warm,timeout=120) as response:assert json.load(response)["done"]
        print("loaded",[(r['name'],r['size_vram']) for r in call(base+"ps")["models"]])
        target=next((m for m in admin_call()["models"] if m["provider"]=="ollama"),None)
        if not target:
            target=admin_call("/models",dict(provider="ollama",model="qwen3:8b"))
        item=admin_call("/keys",dict(label="本地推理验收",hours=1))
        admin_call("/revisions",publish(target["id"],original["revision"]))
        wait(synced)
        for stream in [False,True]:
            start=time.monotonic()
            req=url.Request(gateway+"chat/completions",json.dumps(dict(model="nexus-chat",stream=stream,max_tokens=96,
                messages=[dict(role="user",content="Return just OK. /no_think")])).encode(),{"Content-Type":"application/json","Authorization":"Bearer "+item["secret"]})
            with url.urlopen(req,timeout=35) as resp:
                b=resp.read()
                assert resp.status==200 and b"nexus-chat" in b and (not stream or b"[DONE]" in b)
                assert b'OK' in b
                print("ollama",stream,resp.status,round((time.monotonic()-start)*1000),"ms")
    finally:
        engine.terminate()
        try:engine.wait(timeout=12)
        except subprocess.TimeoutExpired:engine.kill();engine.wait()
        if item:
            admin_call("/keys/"+item["id"]+"/revoke",{})
            live=admin_call()["history"][0]
            if live["provider"]=="ollama":admin_call("/revisions",publish(original["id"],live["revision"]))
            wait(synced)
if __name__=="__main__":run()
