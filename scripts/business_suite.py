"""从断网容器按本轮差集核对网关和应用回执，只导出脱敏评测摘要。"""
from decimal import Decimal
import json
import re
from business_ledger import reconcile,require
from sandbox import ROOT

CASES=ROOT/"tests/business"


def exercise(docker,containers,home,action):
    secret=next(line.split("=",1)[1] for line in (home/"chat.env").read_text().splitlines()
                if line.startswith("INTERNAL_JWT_SECRET="))
    def logs(role):
        return docker("logs",containers[role])
    url=re.search(r"SANDBOX (http://127[.]0[.]0[.]1:[0-9]+)",logs("vectors"))[1]+"/v1"
    folder=re.search(r"JOURNAL (/tmp/[a-zA-Z0-9_/.-]+)",logs("gateway"))[1]
    def read(role,path):
        script="""import glob,json,sys
for path in glob.glob(sys.argv[1]):
    print(json.dumps(json.load(open(path))))"""
        if role=="gateway":
            raw=docker("exec",containers[role],"python","-c",script,path)
        else:
            raw=docker("exec",containers[role],"sh","-ec",
                       'for f in /tmp/????????-????-????-????-????????????.json; do if test -f "$f"; then cat "$f"; echo; fi; done')
        return [json.loads(line) for line in raw.splitlines() if line.strip()]

    def snapshot():
        events=[e for r in ("chat","agent","analytics") for e in read(r,"")]
        ledger=read("gateway",folder+"/*.ready")
        return events,ledger

    old,prior=snapshot()
    def failures():
        return logs("knowledge_text").count("rerank failed; preserving initial retrieval order")
    prior_failures=failures()
    config=dict(action=action,secret=secret,gateway=url,catalog=json.loads((CASES/"catalog.json").read_text()))
    prior_state=docker("exec",containers["index"],"sh","-ec","if test -f /tmp/index.json; then cat /tmp/index.json; fi")
    try:
        return run_suite(docker,containers,config,failures,prior_failures,snapshot,old,prior)
    except Exception:
        # 栈级回归覆盖对话、工具和网关对账。任何一步失败都恢复上轮可用指针。
        restore="cat >/tmp/restore && mv /tmp/restore /tmp/index.json" if prior_state else "rm -f /tmp/index.json"
        docker("exec","-i",containers["index"],"sh","-ec",restore,data=prior_state)
        raise


def run_suite(docker,containers,config,failures,prior_failures,snapshot,old,prior):
    secret=config["secret"]
    metrics=json.loads(docker("exec","-i",containers["index"],"python","-c",(CASES/"index_cases.py").read_text(),
                              data=json.dumps(config),timeout=420))
    require(failures()==prior_failures,"重排发生降级，结果不计入评测")
    cases=json.loads(docker("exec","-i",containers["mock"],"python","/cases.py",data=secret,timeout=180))
    events,ledger=snapshot()
    keys={e["key"] for e in old}
    previous={r["id"] for r in prior}
    events=[e for e in events if e["key"] not in keys]
    ledger=[dict(r,model="gpt-4.1",input_tokens=r["input"],output_tokens=r["output"],
                 estimated_usd=Decimal(2*r["input"]+8*r["output"])/1000000)
            for r in ledger if r["id"] not in previous]
    proof=reconcile(events,ledger,sandbox=True)
    require(not proof["undelivered"] and {r["project"] for r in ledger}=={21,22,25},"项目或应用回执缺失")
    return dict(decision="SANDBOX",textCalls=proof["calls"],tasks=len(proof["tasks"]),
                checks=cases,**metrics)
