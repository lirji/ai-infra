"""运行中的网关故障隔离与链路关联，测试后恢复验证项目策略。"""
from check import call, gateway, key, manage, wait, ask
from fleet import calls, status
import time
import uuid


def apply(rule):
    updated = manage("/fleet", rule, user="admin")
    version = manage()["policy"]["version"]
    wait(lambda: manage()["policy"]["ack"] >= version)
    return updated


def run():
    initial = status()["settings"]
    assert manage()["history"][0]["provider"] == "mock" and not initial["strict"]
    item = key()
    try:
        rule = apply(dict(initial, strategy="adaptive", a=1, b=0, c=0))
        trace = uuid.uuid4().hex
        header = {"Authorization":"Bearer "+item["secret"], "traceparent":f"00-{trace}-1234567890abcdef-01"}
        def send(text, code):
            return call(gateway+"chat/completions", dict(model="nexus-chat",messages=[dict(role="user",content=text)]),
                        header, code, raw=True)
        before = calls()
        with send("!429",429) as response:
            assert response.headers["X-Trace-Id"] == trace
            rid = response.headers["X-Request-Id"]
        assert status()["nodes"][0]["circuit"] == "open"
        ask(item,status=503)
        assert calls() == before+1
        rule = apply(dict(rule,b=1))
        with send("hello",200) as response:
            assert response.headers["X-Replica"] == "2"
        assert calls() == before+2
        wait(lambda:len(manage("?trace="+trace)["usage"]) == 2)
        records = manage("?trace="+trace)["usage"]
        assert {x["upstream_status"] for x in records} == {429,200}
        assert all(x["matches"]==2 and x["strategy"]=="adaptive" and
                   min(x["queue_ms"],x["admission_ms"],x["header_ms"])>=0 for x in records)
        assert not manage("?trace="+trace,p=1,user="admin")["usage"]
        assert manage("?trace="+rid)["usage"][0]["trace_id"]==trace
        manage("?trace=invalid",status=400)
        apply(dict(rule,b=0))
        deadline = time.monotonic()+20
        while status()["nodes"][0]["circuit"]!="half_open":
            assert time.monotonic()<deadline
            time.sleep(.4)
        assert calls()==before+2
        ask(item)
        assert status()["nodes"][0]["circuit"]=="closed"
        print("429 isolation, no retries, healthy alternative, trace lookup and recovery OK")
    finally:
        try:
            apply(dict(initial,generation=status()["settings"]["generation"]))
        finally:
            manage("/keys/"+item["id"]+"/revoke",{})


if __name__=="__main__":
    run()
