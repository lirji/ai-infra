"""真实控制台的写入冲突、跨项目拒绝和记忆隔离。"""
from live import api,wait,call,manage
import urllib.request,json,uuid
denied=401 if call("http://127.0.0.1:19100/admin/v1/sso").get("primary")=="casdoor" else 403
for area in ("access","billing","incidents"):
    manage("/ops/"+area,status=denied)
    manage("/ops/"+area,status=denied,p=1)
assert len(api("/ops/live")["points"])==60
manage("/ops/incident",{"id":str(uuid.uuid4()),"rule":"not_registered"},409,p=1,user="admin")
keys=[]
try:
    for i in range(2):
        keys.append(api("/keys",dict(label="会话隔离验收",hours=1)))
    target="/ops/owner/"+keys[0]["id"]
    body=dict(team="研发",person="本机验收",version=0)
    manage(target,body,409,p=2,user="admin")
    api(target,body)
    manage(target,body,409,p=1,user="admin")
    assert next(k for k in api("/ops/access")["owners"] if k["id"]==keys[0]["id"])["version"]==1
    wait(lambda:api()["policy"]["ack"]==api()["policy"]["version"])
    url="http://127.0.0.1:19120/v1/memory"
    headers=[{"Authorization":"Bearer "+k["secret"],"X-Expected-Project":"1","Content-Type":"application/json"} for k in keys]
    data=dict(op="save",text="公开测试：研发周报采用中文输出。")
    call(url,data,{**headers[0],"X-Expected-Project":"2"},403)
    call(url,dict(data,days=31),headers[0],400)
    assert call(url,dict(data,days=30),headers[0])["tokens"]>0
    data["op"]="search"
    assert call(url,data,headers[1])["matches"]==[]
    assert call(url,data,headers[0])["matches"][0]["text"]==data["text"]
    with urllib.request.urlopen(urllib.request.Request(url,headers=headers[0],method="DELETE")) as res:
        assert json.load(res)["deleted"]==1
    assert call(url,data,headers[0])["matches"]==[]
    print("ops permissions, CAS, OpenAI memory isolation, recall and deletion OK")
finally:
    for k in keys:api("/keys/"+k["id"]+"/revoke",{})
