"""同一 HTTP 服务独立观测三种 SDK。所有密钥、请求和计量均为合成数据。"""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
from zipfile import ZipFile

artifacts = os.environ.get("NEXUS_TEST_SDK_ARTIFACTS")
if not artifacts:
    sys.path.insert(0, "sdk/python")
from nexus import Client, estimate, check_migration

cap = dict(protocolVersion=1, id="nexus-chat", task="chat", maxBodyBytes=8192, maxUserBytes=128, maxOutputTokens=128, stream=True, tools=True)
message = dict(role="user", content="订单")
basic = dict(model="nexus-chat", messages=[message], max_tokens=128)
call = dict(id="c", type="function", function=dict(name="check", arguments="{}"))
tool = dict(basic, messages=[message,dict(role="assistant",tool_calls=[call]),dict(role="tool",tool_call_id="c",content="ok")])
cases = {
    "exact": (dict(basic, user="研"*42+"ab"), "RECEIVED"),
    "long": (dict(basic, user="研"*43), "INVALID"),
    "model": (dict(basic, model="wrong"), "INVALID"),
    "limit": (dict(basic, max_tokens=129), "INVALID"),
    "bad": (dict(basic, extra="unexpected"), "INVALID"),
    "tool": (tool, "RECEIVED"),
    "orphan": (dict(tool, messages=tool["messages"][:-1]), "INVALID"),
    "json": (dict(basic,response_format={"type":"json_object"}), "RECEIVED"),
    "stream": (dict(basic,stream=True,stream_options=dict(include_usage=True)), "RECEIVED"),
    "cancel": (dict(basic,stream=True), "CANCELED"),
    "lost": (dict(basic,stream=True), "PENDING"),
    "conflict": (basic, "PENDING"),
    "lookup": (basic, "PENDING")
}
assert estimate(1,1,dict(revision="a",input=1000001,output=500000),3)["nanoUsd"]=="5"
assert check_migration(cap,dict(cap,maxUserBytes=127),[cases["exact"][0]])=="BLOCKED"
compatibility = [(cap,"COMPATIBLE"),(dict(cap,protocolVersion=2),"BLOCKED"),
                 (dict(cap,tools="unknown"),"UNVERIFIED"),(dict(cap,protocolVersion=True),"UNVERIFIED")]
for field in cap:
    compatibility.append(({k:v for k,v in cap.items() if k!=field},"UNVERIFIED"))
for target,state in compatibility:
    assert check_migration(cap,target,[basic])==state
    assert check_migration(target,cap,[basic])==("COMPATIBLE" if target is cap else "UNVERIFIED")
observed = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, data):
        assert self.headers["Authorization"] == "Bearer fixture"
        assert self.headers["X-Expected-Project"] == "1"
        self.send_response(status)
        self.send_header("X-Request-Id","second")
        if status == 409:
            self.send_header("X-Original-Request-Id","first")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/v1/capabilities":
            self.reply(200, json.dumps(dict(data=[cap])).encode())
        else:
            assert self.path == "/v1/requests/by-key" and self.headers["Idempotency-Key"] == "lost"
            observed.append("lookup")
            self.reply(404,b"{}")

    def do_POST(self):
        key = self.headers["Idempotency-Key"]
        observed.append(key)
        assert self.path == "/v1/chat/completions"
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert req == cases[key][0]
        if req.get("stream"):
            frame = 'data: {"choices":[{"delta":{"content":"订单"}}]}\r\n\r\ndata: {"choices":[],"usage":{"total_tokens":7}}\n\n'
            self.reply(200, (frame + ("" if key == "lost" else "data: [DONE]\n\n")).encode())
        else:
            self.reply(409 if key=="conflict" else 200,b'{"choices":[{}]}')


def verify(results):
    assert len(results) == len(cases)
    assert observed == [k for k, (_, state) in cases.items() if state!="INVALID"], observed
    for (key, (_, state)), result in zip(cases.items(), results):
        assert result["state"] == state, (key,result)
        if key == "stream":
            assert result["usage"]["total_tokens"] == 7
        if key == "conflict":
            assert result["requestId"] == "first"
    observed.clear()


def python(origin):
    client = Client(origin, 1, "fixture")
    info = client.discover()["data"]["data"][0]
    for key,(req,_) in cases.items():
        try:
            receive = (lambda frame:key!="cancel") if req.get("stream") else None
            yield client.lookup("lost") if key=="lookup" else client.chat(info,req,key,receive)
        except ValueError:
            yield dict(state="INVALID")


with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1",0), Handler) as server:
    Thread(target=server.serve_forever,daemon=True).start()
    origin = "http://127.0.0.1:"+str(server.server_port)
    verify(list(python(origin)))
    payload = json.dumps(dict(inputs=[dict(id=k,request=r) for k,(r,_) in cases.items()],
                              compatibility=compatibility)).encode()
    with ZipFile("control/target/control-1.0-SNAPSHOT.jar") as jar:
        for entry in jar.namelist():
            if entry.startswith("BOOT-INF/lib/jackson-") and entry.endswith(".jar"):
                (Path(tmp)/Path(entry).name).write_bytes(jar.read(entry))
    cp = tmp+":"+tmp+"/*"
    if artifacts:
        folder=Path(artifacts)
        cp += ":"+str(next(folder.glob("*.jar")))
        project=Path(tmp)/"node"
        project.mkdir()
        (project/"package.json").write_text('{"private":true}')
        subprocess.run(["npm","install","--offline","--no-audit","--no-fund","--ignore-scripts",
                        str(next(folder.glob("*.tgz")))],cwd=project,check=True)
        (project/"consumer.ts").write_text('import {Client} from "@nexusai/chat-client"; export const C=Client;')
        subprocess.run(["nexus-console/node_modules/.bin/tsc","--strict","--target","es2022","--module","commonjs",
                        "--moduleResolution","node","--noEmit",str(project/"consumer.ts")],check=True)
        module=str(project/"node_modules/@nexusai/chat-client")
        sources=[]
    else:
        sources=["sdk/java/NexusClient.java"]
        subprocess.run(["nexus-console/node_modules/.bin/tsc","--strict","--target","es2022","--module","commonjs",
                        "--outDir",tmp,"sdk/typescript/nexus.ts"],check=True)
        module=tmp+"/nexus.js"
    subprocess.run(["javac","-encoding","UTF-8","-cp",cp,"-d",tmp,*sources,"tests/SdkProbe.java"],check=True)
    for cmd in (["java","-cp",cp,"SdkProbe"], ["node","tests/sdk_probe.cjs",module]):
        result = subprocess.check_output(cmd+[origin],input=payload,timeout=30)
        verify([json.loads(line) for line in result.splitlines()])
    server.shutdown()
print("PASS SDK Python, Java, TypeScript single submission, UTF-8, tools, SSE, cancellation, conflict and lookup")
