"""两次真实 OpenAI 生成，分别经过两个演练入口，比较同一对话的用量。"""
import json,subprocess,urllib.request
from contextlib import ExitStack
from check import wait
from live import api


def available(url):
    try:
        with urllib.request.urlopen(url+"/ready",timeout=.7) as resp:
            return int(resp.read())>0
    except OSError:
        return False


def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        proc.wait(timeout=5)
    proc.stdout.close()


def run():
    assert api()["live"]
    with ExitStack() as cleanup:
        nodes=[]
        for _ in range(2):
            proc=subprocess.Popen([".local/gateway","ingress"],env={"NEXUS_DRILL_INGRESS":"1"},stdout=subprocess.PIPE,text=True)
            cleanup.callback(stop,proc)
            addr=proc.stdout.readline().strip()
            assert addr.startswith("127.0.0.1:")
            nodes.append(("http://"+addr,proc))
        wait(lambda:all(available(url) for url,_ in nodes))
        key=api("/keys",dict(label="窗口与入口切换",hours=1))
        cleanup.callback(api,"/keys/"+key["id"]+"/revoke",{})
        wait(lambda:len([n for n in api("/platform")["nodes"] if n["online"] and n["version"]>=key["version"]])==2)
        messages=[dict(role="user",content="记住编号是 731。"),dict(role="assistant",content="已记住。")]
        for i in range(9):
            messages.extend([dict(role="user",content=str(i)+" 请确认记录。"),dict(role="assistant",content="已确认。"*28)])
        messages.append(dict(role="user",content="最开始的编号是什么？只输出数字。"))
        data=json.dumps(dict(model="nexus-chat",messages=messages,max_tokens=32),ensure_ascii=False).encode()
        usage=[]
        for i,mode in enumerate(("off","window")):
            if i:stop(nodes[0][1])
            # 只在出站前切换，发出后不重放任何请求。
            url=next(url for url,_ in nodes if available(url))
            assert url==nodes[i][0]
            h={"Authorization":"Bearer "+key["secret"],"X-Nexus-Context":mode,"Content-Type":"application/json"}
            req=urllib.request.Request(url+"/v1/chat/completions",data,h)
            with urllib.request.urlopen(req,timeout=36) as resp:
                rid=resp.headers["X-Request-Id"]
                if i:assert int(resp.headers["X-Context-Dropped-Bytes"])>0
                assert json.load(resp)["choices"][0]["message"]["content"].strip()=="731"
            wait(lambda:api("?trace="+rid)["usage"])
            row=api("?trace="+rid)["usage"][0]
            assert row["provider"]=="openai" and row["outcome"]=="SUCCEEDED"
            usage.append(row["input_tokens"])
        assert usage[0]>usage[1]
        print("ingress switch OK, first turn retained, input tokens",usage)

if __name__=="__main__":run()
