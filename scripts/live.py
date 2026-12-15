"""仅发布研发项目，保留已生效的 OpenAI 路由，不修改团队项目。"""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tests"))
from check import manage, publish, wait

def admin(path="",body=None):
    return manage(path,body,p=1,user="admin")

def synced():
    policy=admin()["policy"]
    return policy["ack"]==policy["version"]

if __name__=="__main__":
    state=admin()
    if not state.get("live") or state["enabled"]!="openai":
        raise RuntimeError("要求真实 OpenAI 工作区")
    route=state["history"][0]
    if route["provider"]!="openai":
        if route["baseline"] or route["provider"]!="mock":
            raise RuntimeError("已有其它发布或灰度，未覆盖")
        target=next((m for m in state["models"] if m["provider"]=="openai" and m["model"]=="gpt-4.1"),None)
        if not target:
            target=admin("/models",dict(provider="openai",model="gpt-4.1"))
        admin("/revisions",publish(target["id"],route["revision"]))
    wait(synced)
    route=admin()["history"][0]
    if route["provider"]!="openai":raise RuntimeError("路由未生效")
    print("OpenAI ·",route["model"],"revision",route["revision"])
