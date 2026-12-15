"""使用同一套灰度逻辑测试本地故障回退与显式 OpenAI 双模型联调。"""
from decimal import Decimal
import hashlib
import json
import os
import sys
from check import call, gateway, manage, publish, wait


def bucket(project, item):
    digest = hashlib.sha256(f"{project}/{item['id']}".encode()).digest()
    return int.from_bytes(digest[:4], "big") % 100


def run(live=False,paper=False,quality=False):
    if not __debug__:raise RuntimeError("灰度验证必须保留断言")
    project = 1 if live else 2
    provider = "openai" if live else "mock"
    def api(path="", body=None, status=200):
        return manage(path, body, status, p=project, user="admin" if live else "team")
    def synced():
        policy = api()["policy"]
        if policy["version"] != policy["ack"]:return False
        # 入口会轮询两个网关，单节点确认不能保证另一节点也已切换。
        return not live or len([n for n in api("/platform")["nodes"] if n["online"] and n["version"]>=policy["version"]])==2
    def register(name):
        return next((x for x in api()["models"] if x["model"] == name and x["provider"] == provider), None) or api(
            "/models", dict(provider=provider, model=name))
    original = api()["history"][0]
    expected="openai" if api().get("live") else "mock"
    if original["provider"]!=expected or original["baseline"] or api()["enabled"] != provider:
        raise RuntimeError("要求初始全量发布且运行模式与测试匹配")
    if live and any(row["active"] for row in api("/platform")["keys"]):
        raise RuntimeError("仅允许在空闲的研发项目验证换模")
    base = register("gpt-4.1-mini") if live else original
    target = register("gpt-4.1" if live else "mock-canary")
    if base["id"] == target["id"]:
        raise RuntimeError("候选模型与基线相同")
    issued = []
    owned = {}
    def release(model, previous, percent=100):
        body = dict(publish(model["id"],previous),percent=percent)
        rev = api("/revisions",body)["revision"]
        owned[rev] = model["id"]
        assert api("/revisions",body)["revision"]==rev
        api("/revisions",dict(body,percent=1 if percent!=1 else 2),409)
        wait(synced)
        return rev
    try:
        for _ in range(6):
            issued.append(api("/keys",dict(label="独立试卷验证" if paper else "灰度路由验证",hours=1)))
            if bucket(project,issued[0]) != bucket(project,issued[-1]):
                break
        low,high = sorted([issued[0],issued[-1]],key=lambda k:bucket(project,k))
        pct = bucket(project,high)
        assert 0<=bucket(project,low)<pct
        old = original["revision"]
        if live:
            old = release(base,old)
        api("/revisions",dict(publish(target["id"],old),percent=0),400)
        api("/revisions",dict(publish(base["id"],old),percent=pct),409)
        rev = release(target,old,pct)
        api("/revisions",dict(publish(base["id"],rev),percent=50),409)
        legacy = call("http://127.0.0.1:19101/internal/v1/snapshots/current",
                      headers={"X-Service":os.environ["CONTROL_SERVICE_TOKEN"]})
        assert next(x for x in legacy["routes"] if x["project"]==project)["revision"]==old

        if quality:
            if callable(quality):
                evaluate=quality
            elif quality=="scale":
                from scale_eval import evaluate
            elif quality=="holdout":
                from holdout import evaluate
            elif quality=="open":
                from open_eval import evaluate
            elif quality=="routing":
                from platform_live import evaluate
            elif quality=="suite":
                from benchmark_v2 import evaluate
            else:
                from live_quality import evaluate
            assert api()["live"]
            evaluate(api,high,low)
            return
        if paper:
            endpoint="http://127.0.0.1:19101/internal/v1/paper"
            headers={"X-Service":os.environ["CONTROL_SERVICE_TOKEN"]}
            prompt=call(endpoint,headers=headers)["prompt"]
            assert len(prompt.encode())<=512
            def exam(item):
                payload=dict(model="nexus-chat",max_tokens=128 if expected=="openai" else 32,messages=[dict(role="user",content=prompt)])
                import urllib.request
                req=urllib.request.Request(gateway+"chat/completions",json.dumps(payload).encode(),
                    {"Authorization":"Bearer "+item["secret"],"Content-Type":"application/json"})
                with urllib.request.urlopen(req,timeout=35) as res:
                    choice=json.load(res)["choices"][0]
                    rid=res.headers["X-Request-Id"]
                wait(lambda:api("?trace="+rid)["usage"])
                return dict(id=rid,answer=choice["message"]["content"],stopped=choice["finish_reason"]=="stop")
            pair=dict(mini=exam(high),full=exam(low))
            call(endpoint,dict(pair,full=pair["mini"]),headers,409)
            call(endpoint,pair,headers)
            call(endpoint,pair,headers,409)
            rows=[x for x in api("/insights")["samples"] if x["request_id"] in [pair["mini"]["id"],pair["full"]["id"]]]
            assert len(rows)==2
            for x in rows:
                detail=json.loads(x["details"])
                print(x["variant"],str(sum(detail["scores"]))+"/12" if detail["valid"] else "invalid format",x["duration_ms"],x["estimated_usd"])
            return
        def send(key, expected, fail=False, reason=None):
            stream = expected==rev
            payload = dict(model="nexus-chat",stream=stream,max_tokens=32,
                messages=[dict(role="user",content="!eof" if fail else "请只回复 OK")])
            request_headers={"Authorization":"Bearer "+key["secret"]}
            if reason:
                request_headers["X-Nexus-Route"]="auto"
                if reason!="economy":
                    payload["messages"][0]["content"]="分析代码并解释原因"
            with call(gateway+"chat/completions",payload,request_headers,raw=True) as res:
                if reason:assert res.headers["X-Route-Reason"]==reason
                body = res.read()
                assert int(res.headers["X-Route-Revision"])==expected
                if stream:
                    assert (b"[DONE]" in body) != fail
                path = "?trace="+res.headers["X-Request-Id"]
            wait(lambda:api(path)["usage"])
            row = api(path)["usage"][0]
            assert row["revision"]==expected and row["outcome"]==("FAILED" if fail else "SUCCEEDED")
            if live:
                assert row["model"]==("gpt-4.1-mini" if expected==old else "gpt-4.1")
                # 只保存是否精确匹配的判定，流式回答可能跨多个片段。
                if stream:
                    frames=[json.loads(line[5:]) for line in body.splitlines()
                            if line.startswith(b"data:") and line[5:].strip()!=b"[DONE]"]
                    choices=[choice for frame in frames for choice in frame.get("choices",[])]
                    text="".join(choice.get("delta",{}).get("content") or "" for choice in choices)
                    stopped=any(choice.get("finish_reason")=="stop" for choice in choices)
                else:
                    choice=json.loads(body)["choices"][0]
                    text=choice["message"]["content"]
                    stopped=choice["finish_reason"]=="stop"
                row["matched"]=stopped and text.strip()=="OK"
                cost = Decimal(4*row["input_tokens"]-3*row["cached_tokens"]+16*row["output_tokens"])/10000000
                assert Decimal(str(row["estimated_usd"])) == (cost if expected==old else cost*5)
                print(row["model"], row["input_tokens"],row["output_tokens"],row["estimated_usd"])
            return row
        stable=send(high,old)
        candidate=send(low,rev)
        if live:
            endpoint="http://127.0.0.1:19101/internal/v1/comparison"
            headers={"X-Service":os.environ["CONTROL_SERVICE_TOKEN"]}
            pair=dict(mini=stable["id"],full=candidate["id"],miniPass=stable["matched"],fullPass=candidate["matched"])
            call(endpoint,dict(pair,full=stable["id"]),headers,409)
            call(endpoint,pair,headers)
            call(endpoint,pair,headers,409)
            print("OpenAI exact OK",pair["miniPass"],pair["fullPass"])
            return
        send(low,old,reason="economy")
        send(high,old,reason="fixed")
        send(low,rev,reason="complex")
        for _ in range(2):
            send(low,rev,True)
        assert api()["history"][0]["window"]==dict(samples=4,failures=2)
        failed = send(low,rev,True)
        wait(synced)
        after = api()["history"][0]
        assert after["automatic"] and after["revision"]==rev+1 and after["id"]==base["id"]
        # 重放已回滚版本的最后一个失败事件，不能再推进版本或重复计数。
        event=dict(id=failed["id"],key=low["id"],project=project,revision=rev,outcome="FAILED",
                   input=failed["input_tokens"],output=failed["output_tokens"],duration=failed["duration_ms"],
                   first=failed["first_ms"],cached=failed["cached_tokens"])
        for field in ("trace_id","strategy","queue_ms","admission_ms","header_ms","upstream_status","replica"):
            event[field]=failed[field]
        call("http://127.0.0.1:19101/internal/v1/usage",event,{"X-Service":os.environ["CONTROL_SERVICE_TOKEN"]})
        assert api()["history"][0]["revision"]==rev+1
        send(low,rev+1)
        print("Stable cohorts, legacy snapshots, conflict checks and automatic rollback OK")
    finally:
        try:
            active=api()["history"][0]
            if owned.get(active["revision"])==active["id"]:
                api("/revisions",publish(original["id"],active["revision"]))
        finally:
            for item in issued:
                api("/keys/"+item["id"]+"/revoke",{})
            wait(synced)


if __name__=="__main__":
    modes={"--scale":"scale","--holdout":"holdout","--openai":False,"--paper":False,"--quality":True,"--suite":"suite","--routing":"routing","--open":"open"}
    if len(sys.argv)>2 or (len(sys.argv)==2 and sys.argv[1] not in modes):
        raise SystemExit("未知测试参数")
    arg=sys.argv[1] if len(sys.argv)>1 else ""
    run(bool(arg),arg=="--paper",modes.get(arg,False))
