"""仅在隔离控制面执行合成验收。默认只注入传输错误，显式 --openai 才发送生成请求。"""
import argparse
from decimal import Decimal
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

sys.path.insert(0,"scripts")
import budget
import check
from private_database import temporary_database
from gpt_scenarios import FULL,MINI,scenarios
from v9_evaluation import digest,require

LIMIT=50_000_000


class Trial:
    """一轮独立项目账本。未决或超限时只保留原号，避免未知的再次出站。"""
    def __init__(self,base,binary,output,live):
        self.base,self.binary,self.output,self.live=base,binary,output,live
        self.calls=[]
        self.total=0
        self.intent=set()
        self.run=uuid4().hex
        self.keys={}
        for model,endpoint in base.items():
            check.admin=endpoint+"/admin/v1/projects/"
            dep=self.admin("/models",dict(provider="openai",model=model))["id"]
            require(self.admin("/revisions",check.publish(dep,1))["revision"]==2)
            rule=self.admin("/fleet")["settings"]
            self.admin("/fleet",dict(rule,daily_usd=0.025))
            self.admin("/governance/guard",dict(version=0,mode="MASK",allow="",outbound=True,
                injection=True,inspect=False,keyRpm=0,modelRpm=0,preference="BALANCED"))
            self.keys[model]=self.admin("/keys",dict(label="合成专项验收",hours=1))["secret"]
            if model==MINI:
                target=self.admin("/models",dict(provider="openai",model=FULL))["id"]
                check.manage("/revisions",dict(check.publish(target,2),percent=10),412,p=1,user="admin")
                require(self.admin("")["history"][0]["revision"]==2)
                self.record(dict(event="GATE",expected=412,revision=2))

    def admin(self,path,body=None):
        return check.manage(path,body,p=1,user="admin")

    def record(self,row):
        with self.output.open("a") as f:
            print(json.dumps(row,ensure_ascii=False),file=f)

    def ask(self,label,model,prompt,fault=False):
        require(self.live or fault)
        require(label not in self.intent and len(self.intent)<24 and self.total<LIMIT)
        require(len(prompt.encode())<=1800)
        check.admin=self.base[model]+"/admin/v1/projects/"
        self.intent.add(label)
        body=dict(model="nexus-chat",messages=[dict(role="user",content=prompt)],max_tokens=160)
        intent=digest([self.run,label])
        self.record(dict(event="START",intent=intent,label=label,model=model,inputDigest=digest(body),fault=fault))
        env={k:os.environ[k] for k in ("PATH","HOME","HTTPS_PROXY","NO_PROXY") if k in os.environ}
        env.update(OPENAI_API_KEY=os.environ["OPENAI_API_KEY"] if self.live and not fault else "offline",
            NEXUS_PROVIDER="openai",NEXUS_LIVE="1",CONTROL_SERVICE_TOKEN=budget.TOKEN,SPECIALTY_LOOPBACK=self.base[model])
        packet=dict(model=model,key=self.keys[model],intent=intent,body=body,fault=fault)
        result=subprocess.run([self.binary,"-test.run=^TestSpecialtyLive$","-test.v"],input=json.dumps(packet),
            env=env,text=True,capture_output=True,timeout=55)
        if result.returncode:
            for line in result.stdout.splitlines():
                if "specialty_live_test.go:" in line:
                    print(line[:120],file=sys.stderr)
            raise RuntimeError("网关未确认，停止重投")
        line,=[x for x in result.stdout.splitlines() if x.startswith("RESULT ")]
        got=json.loads(line[7:])
        request=got["request"]
        require(request and not any(x["request"]==request for x in self.calls))
        self.record(dict(event="RESPONSE",intent=intent,**got))
        path="?trace="+request
        check.wait(lambda:self.admin(path)["usage"])
        row,=self.admin(path)["usage"]
        expected=2
        require(row["revision"]==int(got["revision"])==expected and row["model"]==model)
        require(row["outcome"]==("FAILED" if fault else "SUCCEEDED"))
        require(got["status"] in (502,503) if fault else got["status"]==200)
        if not fault:
            require(row["input_tokens"]>0 and row["output_tokens"]>0)
            nano=int(Decimal(str(row["estimated_usd"]))*10**9)
            require(nano==(400*row["input_tokens"]-300*row["cached_tokens"]+1600*row["output_tokens"])*(5 if model==FULL else 1))
            self.total+=nano
            require(self.total<=LIMIT)
        else:
            # 故障在测试传输层注入，不伪造供应商用量，账本原样保留未知。
            require(row["estimated_usd"] is None and row["input_tokens"] is None and row["output_tokens"] is None)
            nano=None
        entry=dict(label=label,model=model,request=request,revision=expected,ms=got["ms"],status=got["status"],
                   nano=nano,inputs=row["input_tokens"],outputs=row["output_tokens"],injected=fault)
        if not fault and row["cached_tokens"]:
            entry["cached"]=row["cached_tokens"]
        self.calls.append(entry)
        self.record(dict(event="LEDGER",intent=intent,**entry))
        print(label,model,got["status"],expected,nano,flush=True)
        return got.get("answer","").strip()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openai",action="store_true")
    parser.add_argument("--policy-only",action="store_true")
    args=parser.parse_args()
    live=args.openai
    require(live or not args.policy_only)
    require(__debug__ and (not live or bool(os.getenv("OPENAI_API_KEY"))))
    os.umask(0o077)
    for key in ("DB_PASSWORD","ADMIN_PASSWORD","TEAM_PASSWORD"):
        os.environ[key]=secrets.token_hex(24)
    Path(".local").mkdir(exist_ok=True)
    output=Path(".local")/("specialty-"+uuid4().hex+".jsonl")
    print(output,flush=True)
    with TemporaryDirectory() as tmp,temporary_database() as private:
        binary=Path(tmp).resolve()/"gateway.test"
        subprocess.run(["go","test","-c","-o",binary,"."],cwd="gateway",check=True)
        def execute(first):
            def compare(second):
                run=Trial({MINI:first,FULL:second},binary,output,live)
                if args.policy_only:
                    from gpt_scenarios import policies
                    result=policies(run)
                    run.record(dict(event="D04",result=result,totalNano=run.total))
                    print(result)
                    require(all(row["releaseCandidate"] for row in result["answersAndCitations"].values()))
                    return
                if live:
                    return scenarios(run)
                run.ask("offline",FULL,"Reply only OK",fault=True)
            with temporary_database() as other:
                budget.run(compare,private=other,extra={"NEXUS_LIVE":"1","JAVA_TOOL_OPTIONS":"-XX:TieredStopAtLevel=1"})
        budget.run(execute,private=private,extra={"NEXUS_LIVE":"1","JAVA_TOOL_OPTIONS":"-XX:TieredStopAtLevel=1"})


if __name__=="__main__":
    main()
