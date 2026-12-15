"""导入已授权导出的 UTC 汇总 CSV，核对本地费用并生成日、周、月报告。"""
import argparse,csv,fcntl,hashlib,io,json,os,re,subprocess,tempfile,time
from datetime import date,datetime,timezone
from pathlib import Path
from reconcile import compare

def query(service,sql):
    db="nexus_vectors" if service=="vectors" else "nexus"
    return subprocess.check_output(["docker","compose","exec","-T",service,"psql","-X","-qAt","-v","ON_ERROR_STOP=1","-U","nexus","-d",db],input=sql.encode()).decode().strip()

def payload(file):
    raw=file.read_bytes()
    reader=csv.DictReader(io.StringIO(raw.decode("utf-8-sig"),newline=""),strict=True)
    fields={"project","day","model","kind","currency","usd"}
    if not reader.fieldnames or len(reader.fieldnames)!=len(fields) or set(reader.fieldnames)!=fields:
        raise ValueError("请核对账单列名和重复列")
    today=datetime.now(timezone.utc).date()
    rows=[]
    for r in reader:
        if (set(r)!=fields or any(not v or v.strip()!=v or not v.isprintable() for v in r.values())
            or r["project"] not in ("1","2") or len(r["model"])>80
            or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",r["day"])
            or date.fromisoformat(r["day"])>today
            or not re.fullmatch(r"[0-9]{1,11}(?:[.][0-9]{1,9})?",r["usd"])):
            raise ValueError(f"无效账单行 {reader.line_num}")
        rows.append(r)
    if not rows:raise ValueError("空账单")
    list(compare([],rows))
    return rows,hashlib.sha256(raw).hexdigest()

def preview_sql(rows):
    return Path("scripts/invoice_preview.sql").read_text().replace("-- rows",json.dumps(rows).encode().hex())

def preview(file):
    rows,digest=payload(file)
    report=query("db",preview_sql(rows))
    print('{"sha256":"'+digest+'","report":'+report+'}')
    return 2 if json.loads(report)["conflicts"] else 0

def run(file=None):
    rows,digest=payload(file) if file else ([],"")
    vectors=json.loads(query("vectors","""select coalesce(json_agg(t),'[]') from (
      select project,(started at time zone 'UTC')::date billed,coalesce(sum(tokens),0) tokens,
       count(*) filter(where tokens is null) unresolved from embedding_usage where project>0 group by 1,2)t;"""))
    raw=json.dumps(dict(rows=rows,vectors=vectors,source=digest))
    result=query("db",Path("scripts/billing.sql").read_text().replace("-- load",raw.encode().hex()))
    return result

def export(file=None):
    # 定时同步和人工导入共用进程锁，避免较旧快照覆盖刚导入的结果。
    target=Path(".local/billing.json")
    with target.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        result=run(file)
        count=len(json.loads(result)["lines"])
        # 直接保留 PostgreSQL 序列化的十进制金额，避免浮点转换损失精度。
        with tempfile.NamedTemporaryFile(mode="w",dir=target.parent,delete=False) as f:
            f.write(result+"\n")
        os.replace(f.name,target)
        print(target,count,"rows",flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file",nargs="?",type=Path)
    parser.add_argument("--preview",action="store_true",help="只读核对 CSV，已有金额冲突时退出码为 2")
    parser.add_argument("--watch",action="store_true")
    args=parser.parse_args()
    if args.watch and (args.file or args.preview):parser.error("定时同步不接受文件或预检参数")
    if args.preview:
        if not args.file:parser.error("预检需要 CSV 文件")
        raise SystemExit(preview(args.file))
    if args.watch:
        while True:
            try:export()
            except (subprocess.SubprocessError,ValueError,OSError):
                print("账本同步暂不可用，保留原报告",flush=True)
            time.sleep(60)
    else:export(args.file)
