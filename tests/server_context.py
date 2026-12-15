"""通过两台真实网关轮换验证摘要复用、跨密钥、纠错与遗忘。"""
from live import api,wait
from check import call
import urllib.request,json,time
from pathlib import Path

url="http://127.0.0.1:19120/v1/"
def run():
    keys=[]
    stats=[]
    def send(messages,session="public",budget=512,recall=False):
        data=dict(model="nexus-chat",messages=messages,max_tokens=80)
        req=urllib.request.Request(url+"chat/completions",json.dumps(data).encode(),{**h,"X-Nexus-Context":"auto","X-Nexus-Session":session,"X-Nexus-Budget":str(budget),"X-Nexus-Recall":"on" if recall else "off"})
        with urllib.request.urlopen(req,timeout=40) as res:
            out=json.load(res)["choices"][0]["message"]["content"]
            row={k:res.headers.get("X-"+k) for k in ["Summary-Id","Context-Before","Context-After","Context-Covered","Recall-Tokens","Request-Id"]}
            stats.append(row)
            assert int(row["Context-After"])<=budget
            return out,row
    def u(q):return dict(role="user",content=q)
    try:
        assert api()["live"] and not any(x["active"] for x in api()["keys"])
        for i in range(2):keys.append(api("/keys",dict(label="增量验证",hours=1)))
        wait(lambda:api()["policy"]["ack"]==api()["policy"]["version"])
        h={"Authorization":"Bearer "+keys[0]["secret"],"Content-Type":"application/json","X-Expected-Project":"1"}
        scope={**h,"X-Nexus-Session":"public"}
        def state():return call(url+"memory",{},scope)
        def clear():
            with urllib.request.urlopen(urllib.request.Request(url+"memory",headers=scope,method="DELETE")) as r:return json.load(r)
        send([u("记住：城市=上海。回复好")])
        assert state()["Facts"]["城市"]=="上海"
        send([u("我的城市是苏州。回复好")])
        assert state()["Facts"]=={"城市":"苏州"}
        assert not call(url+"memory",{},{**scope,"Authorization":"Bearer "+keys[1]["secret"]})["Facts"]
        assert "苏州" in send([u("我的城市是哪里？")])[0]
        assert clear()["deleted"]==1 and not state()["Facts"]
        text="公开资料：春季会议地点为南楼。"
        call(url+"memory",dict(op="save",text=text),h)
        assert "南楼" in send([u("公开资料：春季会议地点为哪里？")],recall=True)[0]
        history=[u("唯一有效的工单号为 75831，后续不要改变。"),dict(role="assistant",content="已确认。")]
        filler=[u("以下是无关的归档备注，全部忽略。"*11),dict(role="assistant",content="已忽略。")]
        q=u("只输出刚才的工单号。")
        history+=filler*8
        full=send(history+[q],budget=4096)
        first=send(history+[q])
        second=send(history+[q])
        more=send(history+filler*4+[q])
        assert full[1]["Summary-Id"] is None and first[1]["Summary-Id"] and not second[1]["Summary-Id"] and more[1]["Summary-Id"]
        assert int(more[1]["Context-Covered"])>int(first[1]["Context-Covered"]) and len(state()["History"])==2
        assert clear()["deleted"]==1
        ids=[r[k] for r in stats for k in ["Summary-Id","Request-Id"] if r[k]]
        wait(lambda:api("?trace="+ids[-1])["usage"])
        rows=[api("?trace="+i)["usage"][0] for i in ids]
        assert all(r["provider"]=="openai" and r["outcome"]=="SUCCEEDED" for r in rows)
        report=dict(correct=[v[0].strip()=="75831" for v in (full,first,second,more)],inputs=[r["input_tokens"] for r in rows],usd=[r["estimated_usd"] for r in rows],coverage=[r["Context-Covered"] for r in stats])
        print(report,flush=True)
        assert all(report["correct"])
        Path(".local/server-context.json").write_text(json.dumps(report,indent=2)+"\n")
    finally:
        for k in keys:
            api("/keys/"+k["id"]+"/revoke",{})
if __name__=="__main__":run()
