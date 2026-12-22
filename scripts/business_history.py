"""可信本机评测任务直接入库。无上传接口，客户端提供的结论不参与发布。"""
import argparse
import http.client
import json
from pathlib import Path
import uuid
from business_gate import assess, capture, retrieval, require
import subprocess


def statement(project, run, decision, summary, deployment=None, receipts=(), baseline=None):
    """写入时与发布串行，运行编号或网关凭据重复时整笔拒绝。"""
    project = int(project)
    mode = "LIVE" if deployment else "SANDBOX"
    require(project>0 and decision in ("HOLD","REVIEW","SANDBOX"),"无效目标")
    target = f"'{uuid.UUID(deployment)}'" if deployment else "null"
    run = uuid.UUID(str(run))
    def data(value):
        encoded=json.dumps(value,allow_nan=False).encode().hex()
        return f"convert_from(decode('{encoded}','hex'),'UTF8')::jsonb"
    guard = f"and coalesce(r.baseline,r.revision)={int(baseline)}" if baseline else ""
    return f"""begin;
    set local lock_timeout='3s';
    select 1 from project where id={project} for update;
    insert into business_review(run,project,baseline,deployment,mode,decision,summary)
    values('{run}',{project},(select coalesce(r.baseline,r.revision) from project p join route_revision r
       on r.project=p.id and r.revision=p.revision where p.id={project} {guard}),
       {target},'{mode}','{decision}',{data(summary)});
    insert into business_receipt(run,request_id,side,sample)
    select '{run}',request_id,side,sample from jsonb_to_recordset({data(receipts)})
        as t(request_id uuid,side text,sample text);
    update business_review set decision='HOLD', summary=summary||'{{"reason":"LEDGER_MISMATCH"}}'::jsonb
       where run='{run}' and decision='REVIEW' and not business_ready(project,baseline,deployment);
    select decision from business_review where run='{run}';
    commit;"""


def record(sql):
    owner=(Path(__file__).resolve().parents[1]/".local/budget/owner").read_text().strip()
    require(owner=="native","仅允许本机原生预算工作区记录评测")
    command=["docker","--context","desktop-linux","exec","-i","nexusai-db-1",
             "psql","-XqAt","-v","ON_ERROR_STOP=1","-U","nexus","-d","nexus"]
    return subprocess.check_output(command,input=sql,text=True,timeout=30).strip().splitlines()[-1]


def live(args):
    """读取受信评测机的双跑输出，再向固定环境拉取每个追踪，拒收离线导出。"""
    target = str(uuid.UUID(args.deployment))
    reason = "INVALID_REPORT"
    try:
        report=json.loads(args.report.read_text())
        manifest=json.loads(args.manifest.read_text())
        require(report["mode"]=="live" and report["suiteName"]=="nexus-customer","需要客服评测")
        evidence=capture(report,manifest,args.control)
        reason="QUALITY_LATENCY_OR_COST"
        result=assess(report,evidence)
        require(evidence["oracle"]["project"]==args.project,"基线错误")
        # 两侧必须明确标注已检索的知识快照，拒绝入库时用当前指针补签旧报告。
        for field in ("knowledgeDigest","contract","artifactDigest"):
            value=manifest["oracle"][field]
            require(isinstance(value,str) and value==manifest["candidate"][field],"评测版本错配")
            result[field]=value
        for side in ("oracle","candidate"):
            result["targets"][side]["prompt"]=manifest[side]["prompt"]
            result["targets"][side]["deployment"]=str(uuid.UUID(manifest[side]["deployment"]))
        result["retrieval"]=retrieval(report,evidence,args.rag)
        receipts=[]
        for side in ("oracle","candidate"):
            labels={r["workspaceTrace"]:r["id"] for r in report["gate"][side]["results"]}
            for e in evidence[side]["events"]:
                receipts.append(dict(side=side,sample=labels[e["trace"]],request_id=e["inferenceRequest"]))
        sql=statement(args.project,report["runId"],"REVIEW",result,target,receipts,evidence["oracle"]["revision"])
    except (ValueError,TypeError,KeyError,OSError,ArithmeticError,http.client.HTTPException):
        sql=statement(args.project,uuid.uuid4(),"HOLD",dict(reason=reason),target)
    return record(sql)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project",type=int)
    parser.add_argument("deployment")
    parser.add_argument("report",type=Path)
    parser.add_argument("manifest",type=Path)
    parser.add_argument("rag",type=Path)
    parser.add_argument("--control",required=True)
    result=live(parser.parse_args())
    print(result)
    raise SystemExit(0 if result=="REVIEW" else 1)
