"""从断网容器按本轮差集核对网关和应用回执，只导出脱敏评测摘要。"""
from decimal import Decimal
import json
import re
from business_ledger import reconcile,require
from sandbox import ROOT
from business_operations import contract,operations,artifacts

CASES=ROOT/"tests/business"


def probe(docker,container,*args,data,seconds):
    """Docker CLI 超时不会停止容器中的 Python。内部限时，外部只额外等待终止和回收。"""
    return json.loads(docker("exec","-i",container,"timeout","--foreground","-k","2",str(seconds),"python",*args,
                             data=data,timeout=seconds+5))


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
                       'find /tmp -maxdepth 1 -name "????????-????-????-????-????????????.json" -exec awk "1" {} +')
        return [json.loads(line) for line in raw.splitlines() if line.strip()]

    def snapshot():
        events=[e for r in ("chat","agent","analytics") for e in read(r,"")]
        ledger=read("gateway",folder+"/*.ready")
        return events,ledger

    def tools():
        raw=docker("exec",containers["agent"],"sh","-ec",
                   'find /tmp -maxdepth 1 -name "*.span" -exec awk "{print FILENAME,\\$0}" {} +')
        return {line.split(" ",1)[0]:json.loads(line.split(" ",1)[1]) for line in raw.splitlines()}
    existing=set(tools())
    old,prior=snapshot()
    def failures():
        return logs("knowledge_text").count("rerank failed; preserving initial retrieval order")
    prior_failures=failures()
    config=dict(action=action,secret=secret,linked=json.loads((CASES/"linked.json").read_text()),gateway=url,catalog=json.loads((CASES/"catalog.json").read_text()))
    durable=home.parent/"business-data"/"catalog.json"
    if durable.exists():
        config["saved"]=json.loads(durable.read_text())
    prior_state=docker("exec",containers["index"],"sh","-ec","if test -f /tmp/index.json; then cat /tmp/index.json; fi")
    if action=="drill":
        require(prior_state,"先验证当前索引")
        return drill(docker,containers["index"],config,prior_state)
    try:
        build=artifacts(home)
        result=run_suite(docker,containers,config,failures,prior_failures,snapshot,old,prior,tools,existing)
        require(build==artifacts(home),"运行时制品变更")
        result["artifactDigest"]=build
        state=docker("exec",containers["index"],"cat","/tmp/index.json")
        require(json.loads(state)["active"]["digest"]==result["version"],"评测期间索引发生变化")
        temp=durable.with_suffix(".tmp")
        temp.write_text(state)
        temp.replace(durable)
        return result
    except Exception:
        # 栈级回归覆盖对话、工具和网关对账。任何一步失败都恢复上轮可用指针。
        restore="cat >/tmp/restore && mv /tmp/restore /tmp/index.json" if prior_state else "rm -f /tmp/index.json"
        docker("exec","-i",containers["index"],"sh","-ec",restore,data=prior_state)
        raise


def run_suite(docker,containers,config,failures,prior_failures,snapshot,old,prior,tools,existing):
    tested=contract(CASES)
    secret=config["secret"]
    metrics=probe(docker,containers["index"],"-c",(CASES/"index_cases.py").read_text(),
                  data=json.dumps(config),seconds=420)
    require(failures()==prior_failures,"重排发生降级，结果不计入评测")
    cases=probe(docker,containers["mock"],"/cases.py",data=secret,seconds=180)
    active=json.loads(docker("exec",containers["index"],"cat","/tmp/index.json"))["active"]
    payload=dict(secret=secret,linked=config["linked"],entry=metrics.pop("entry"),catalog=active["catalog"],ids=active["ids"])
    portfolio=probe(docker,containers["mock"],"-c",(CASES/"portfolio.py").read_text(),
                    data=json.dumps(payload),seconds=600)
    require(failures()==prior_failures,"扩展评测发生重排降级")
    events,ledger=snapshot()
    keys={e["key"] for e in old}
    previous={r["id"] for r in prior}
    events=[e for e in events if e["key"] not in keys]
    ledger=[dict(r,model="gpt-4.1",input_tokens=r["input"],output_tokens=r["output"],
                 estimated_usd=Decimal(2*r["input"]+8*r["output"])/1000000)
            for r in ledger if r["id"] not in previous]
    proof=reconcile(events,ledger,sandbox=True)
    require(not proof["undelivered"] and {r["project"] for r in ledger}=={21,22,25},"项目或应用回执缺失")
    require(tested==contract(CASES),"评测期间契约变动")
    spans=[v for k,v in tools().items() if k not in existing]
    # 1 次主链路和 15 组各 10 笔独立任务。避免重复回执掩盖缺失或查无数据分支未执行。
    require(len(spans)==len({s["run"] for s in spans})==151
            and sum(s["status"]==404 for s in spans)==15,"订单工具回执不完整或重复")
    breakdown=operations(events,ledger,spans)
    units=breakdown["distribution"]["department"]
    require(units["count"]==5 and Decimal(units["total"])==Decimal(breakdown["usd"]),
            "合成部门缺失或成本未完整归属")
    return dict(decision="SANDBOX",textCalls=proof["calls"],tasks=len(proof["tasks"]),
                portfolio=portfolio,contract=tested,operations=breakdown,
                checks=cases,**metrics)

def drill(docker,index,config,original):
    """只在断网测试栈进行单文档替换和回退，不更改磁盘批准记录。"""
    state=json.loads(original)
    active=state["active"]
    rows=active["catalog"]
    rows[-1][0]+="-revised"
    def execute(action):
        return probe(docker,index,"-c",(CASES/"index_cases.py").read_text(),
                     data=json.dumps(dict(config,catalog=rows,action=action)),seconds=420)
    try:
        changed=execute("rebuild")
        require(changed["delta"]==dict(added=1,removed=1,reused=len(rows)-1,restored=0),"增量范围不符")
        ids=json.loads(docker("exec",index,"cat","/tmp/index.json"))["active"]["ids"]
        require(ids[:-1]==active["ids"][:-1] and ids[-1]!=active["ids"][-1],"复用的文档编号不符")
        restored=execute("rollback")
        require(restored["version"]==active["digest"],"未回到原清单")
        require(json.loads(docker("exec",index,"cat","/tmp/index.json"))["active"]["ids"]==active["ids"],
                "回退后的文档编号发生变化")
        return dict(delta=changed["delta"],rollback=restored["version"],quality=restored["quality"])
    finally:
        docker("exec","-i",index,"sh","-ec","cat >/tmp/restore && mv /tmp/restore /tmp/index.json",data=original)
