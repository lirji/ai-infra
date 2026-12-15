"""导入已授权导出的 UTC 汇总 CSV，核对本地费用并生成日、周、月报告。"""
import os,time,tempfile,csv,hashlib,json,sys,subprocess
from datetime import date
from decimal import Decimal
from pathlib import Path
from reconcile import compare

def query(service,sql):
    db="nexus_vectors" if service=="vectors" else "nexus"
    return subprocess.check_output(["docker","compose","exec","-T",service,"psql","-X","-qAt","-v","ON_ERROR_STOP=1","-U","nexus","-d",db],input=sql.encode()).decode().strip()

def payload(file):
    raw=file.read_bytes()
    rows=list(csv.DictReader(raw.decode("utf-8-sig").splitlines()))
    if not rows:raise ValueError("空账单")
    list(compare([],rows))
    for r in rows:
        if set(r)!={"project","day","model","kind","currency","usd"} or r["project"] not in ("1","2") or len(r["model"])>80 or date.fromisoformat(r["day"])>date.today() or Decimal(r["usd"]).as_tuple().exponent < -9:raise ValueError("无效账单行")
    return rows,hashlib.sha256(raw).hexdigest()

def run(file=None):
    rows,digest=payload(file) if file else ([],"")
    vectors=json.loads(query("vectors","""select coalesce(json_agg(t),'[]') from (
      select project,(started at time zone 'UTC')::date billed,coalesce(sum(tokens),0) tokens,
       count(*) filter(where tokens is null) unresolved from embedding_usage where project>0 group by 1,2)t;"""))
    raw=json.dumps(dict(rows=rows,vectors=vectors,source=digest))
    result=query("db",Path("scripts/billing.sql").read_text().replace("-- load",raw.encode().hex()))
    return json.loads(result)

def export(file=None):
    data=run(file)
    target=Path(".local/billing.json")
    with tempfile.NamedTemporaryFile(mode="w",dir=target.parent,delete=False) as f:
        json.dump(data,f,ensure_ascii=False,indent=2)
    os.replace(f.name,target)
    print(target,len(data["lines"]),"rows")

if __name__=="__main__":
    if sys.argv[1:]==["--watch"]:
        while True:
            try:export()
            except (subprocess.SubprocessError,ValueError,OSError):
                print("账本同步暂不可用，保留原报告",flush=True)
            time.sleep(60)
    else:export(Path(sys.argv[1]) if len(sys.argv)>1 else None)
