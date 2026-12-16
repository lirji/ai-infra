"""从只读账本提取去标识化的 OpenAI 数据，使用嵌入式 ClickHouse 生成项目快照。"""
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

os.environ["OPENBLAS_NUM_THREADS"]="1"
# 固定 chDB 原生查询接口，CSV/JSON 路径无需加载 Pandas 与 Arrow。
from importlib.metadata import distribution
engine=distribution("chdb")
if engine.version!="3.7.2":
    raise RuntimeError("需要 chdb 3.7.2")
sys.path.insert(0,str(engine.locate_file("chdb")))
import _chdb
sys.path.pop(0)

ROOT=Path(__file__).resolve().parents[1]
SQL="""copy (
 select u.project, (coalesce(r.started,u.created) at time zone 'UTC')::date as day,
        u.model,u.outcome,u.duration_ms,coalesce(u.input_tokens,0),coalesce(u.output_tokens,0),
        (s.estimated_usd is not null)::int,coalesce(s.estimated_usd*1000000000,0)::bigint
 from usage_estimate u join spend_line s on s.project=u.project and s.id=u.id
 left join reservation r on r.project=u.project and r.id=u.id
 where u.provider='openai' and u.created>=date_trunc('day',now(),'UTC')-interval '29 days'
 and coalesce(r.started,u.created)>=date_trunc('day',now(),'UTC')-interval '29 days'
 limit 250001
) to stdout with csv"""
QUERY="""select project,day,model,count() calls,sum(priced) priced,sum(nano) nano,
 sum(tokens_in) input,sum(tokens_out) output,countIf(status='FAILED') failed,
 quantileExact(0.95)(duration) p95
 from file('usage.csv', CSV, 'project UInt32, day Date, model String, status String, duration UInt64,
 tokens_in UInt64, tokens_out UInt64, priced UInt8, nano Int64')
 group by project,day,model order by project,day desc,model
 settings max_threads=1,max_memory_usage=134217728,output_format_json_quote_64bit_integers=0
 format JSONEachRow"""


def snapshot(workspace):
    container={"native":"nexusai-db-1","docker":"nexus-openai-db-1"}[workspace]
    target=ROOT/".local/analytics"/workspace
    target.mkdir(parents=True,exist_ok=True)
    if workspace=="docker":
        target.chmod(0o755)  # 只读挂载点须允许容器内的应用用户进入。
    stamp=datetime.now(timezone.utc).isoformat()
    with tempfile.TemporaryDirectory() as tmp:
        original=Path.cwd()
        try:
            os.chdir(tmp)
            with open("usage.csv","wb") as out:
                subprocess.run(["docker","exec","-e","PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=8000",
                    container,"psql","-U","nexus","-d","nexus","-XqAt","-v","ON_ERROR_STOP=1","-c",SQL],
                    stdout=out,timeout=15,check=True)
            with open("usage.csv") as file:
                totals=[0]*5
                for row in csv.reader(file):
                    totals=[a+b for a,b in zip(totals,[1,*map(int,row[-4:])])]
            if totals[0]>250000:
                raise ValueError("超出单次分析上限，保留上次有效报告")
            rows=[]
            if totals[0]:
                result=_chdb.query(QUERY,"JSONEachRow")
                if result.has_error():
                    raise ValueError(result.error_message())
                rows=[json.loads(line) for line in result.bytes().splitlines()]
        finally:
            os.chdir(original)
    if totals!=[sum(r[k] for r in rows) for k in ("calls","input","output","priced","nano")]:
        raise ValueError("聚合核对失败")
    report={"created":stamp,"rows":rows}
    payload=json.dumps(report).encode()
    if len(payload)>=4194304:
        raise ValueError("超过控制面读取上限，保留上次有效报告")
    with tempfile.NamedTemporaryFile(dir=target,delete=False) as file:
        file.write(payload)
    # 目录位于私有工作区，文件供容器内非 root 进程只读访问。
    os.chmod(file.name,0o444)
    os.replace(file.name,target/"summary.json")
    print(workspace,"calls, input, output, priced, nanoUSD",totals,flush=True)


if __name__=="__main__":
    if subprocess.check_output(["docker","context","show"],text=True).strip()!="desktop-linux":
        raise SystemExit("仅面向本机 Docker Desktop")
    for workspace in sys.argv[1:] or ["docker"]:
        snapshot(workspace)
