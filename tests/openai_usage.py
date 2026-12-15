"""仅在 manual openai 模式运行。两次真实请求，写入本地研发工作区。"""
from decimal import Decimal
from check import call, gateway, manage, publish, wait


def admin(path="", body=None):
    return manage(path, body, p=1, user="admin")


def synced():
    policy = admin()["policy"]
    return policy["ack"] == policy["version"]


def run():
    state = admin()
    original = state["history"][0]
    if state["enabled"] != "openai" or original["provider"] != "mock":
        raise RuntimeError("要求 OpenAI 调试模式且研发项目当前绑定 mock")
    model = next((m for m in state["models"] if m["provider"] == "openai" and m["model"] == "gpt-4.1-mini"), None)
    if not model:
        model = admin("/models", dict(provider="openai", model="gpt-4.1-mini"))
    key = admin("/keys", dict(label="OpenAI 用量验证", hours=1))
    try:
        admin("/revisions", publish(model["id"], original["revision"]))
        wait(synced)
        for stream in (False, True):
            payload = dict(model="nexus-chat", stream=stream, max_tokens=32,
                           messages=[dict(role="user", content="请只回复 OK")])
            if stream:
                payload["stream_options"] = {"include_usage": True}
            with call(gateway+"chat/completions", payload,
                      {"Authorization": "Bearer "+key["secret"]}, raw=True) as response:
                rid = response.headers["X-Request-Id"]
                body = response.read()
                assert b"nexus-chat" in body and (not stream or b"[DONE]" in body)
            wait(lambda: any(r["id"] == rid for r in admin()["usage"]))
            row = next(r for r in admin()["usage"] if r["id"] == rid)
            assert row["outcome"] == "SUCCEEDED" and row["provider"] == "openai"
            inp, cached, out = row["input_tokens"], row["cached_tokens"], row["output_tokens"]
            assert 0 <= cached <= inp
            assert row["strategy"]=="direct" and row["upstream_status"]==200
            assert len(row["trace_id"])==32 and row["admission_ms"]>=0
            assert row["header_ms"]>=0 and row["queue_ms"]>=0
            expected = Decimal(4*inp - 3*cached + 16*out) / 10000000
            assert Decimal(str(row["estimated_usd"])) == expected
            print("stream", stream, "input/cache/output", inp, cached, out, "USD", expected, flush=True)
        assert manage()["totals"]["openai_requests"] == 0
    finally:
        try:
            live = admin()["history"][0]
            # 仅恢复本轮版本，不覆盖其他操作者随后发布的路由。
            if live["id"] == model["id"] and live["revision"] == original["revision"] + 1:
                admin("/revisions", publish(original["id"], live["revision"]))
        finally:
            admin("/keys/"+key["id"]+"/revoke", {})
            wait(synced)


if __name__ == "__main__":
    run()
