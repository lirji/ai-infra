"""在调用前冻结双跑的项目、授权来源、模型、提示词、知识与制品。只读，永不启动模型。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import uuid

from business_gate import require
from business_history import record
from business_operations import contract,artifacts

ROOT=Path(__file__).resolve().parents[1]


def capture(home,catalog,tests,targets,read=record):
    current=json.loads(catalog.read_text())["active"]
    digest=hashlib.sha256(json.dumps(current["catalog"],sort_keys=True).encode()).hexdigest()
    require(digest==current["digest"],"清单与内容不符")
    versions=dict(knowledgeDigest=digest,contract=contract(tests),artifactDigest=artifacts(home))
    frozen={}
    for side in ("oracle","candidate"):
        target=targets[side]
        p=target["project"]
        sources=target["allowedSources"]
        require(type(p) is int and p>0 and isinstance(sources,list) and 0<len(sources)<=500
                and all(isinstance(v,str) and 0<len(v)<=256 for v in sources)
                and len(set(sources))==len(sources),"项目或授权来源错误")
        line=read(f"""select json_build_object('revision',r.revision,'model',d.model,
                'deployment',d.id,'prompt',coalesce(t.version,0)) from project p
            join route_revision r on r.project=p.id and r.revision=p.revision
            join deployment d on d.id=r.deployment and d.project=p.id
            left join lateral (select version,percent from prompt_revision where project=p.id
                               order by version desc limit 1) t on true
            where p.id={p} and d.provider='openai' and coalesce(t.percent,100)=100
                 and r.baseline is null""")
        deployment=json.loads(line)
        require(deployment["model"].startswith("gpt-") and deployment["revision"]>0,"目标非稳定 GPT 路由")
        frozen[side]=dict(project=p,allowedSources=sources,**versions,**deployment)
    return frozen


def write(path,data):
    with path.open("x") as file:
        json.dump(data,file,ensure_ascii=False,sort_keys=True)


def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("targets",type=Path,help="预期两侧项目与授权来源清单")
    parser.add_argument("output",type=Path)
    parser.add_argument("--report",type=Path,help="用已冻结清单绑定本次报告，只读取运行号")
    args=parser.parse_args()
    original=json.loads(args.targets.read_text())
    generated=capture(ROOT/".local/business-stack",ROOT/".local/business-data/catalog.json",
                      ROOT/"tests/business",original)
    if args.report:
        require(generated==original,"配置已变或未提前冻结")
        report=json.loads(args.report.read_text())
        require(report["mode"]=="live" and report["suiteName"]=="nexus-customer","不接受模拟报告")
        generated["runId"]=str(uuid.UUID(report["runId"]))
    write(args.output,generated)


if __name__=="__main__":
    main()
