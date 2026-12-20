"""导入已授权导出的 UTC 汇总 CSV，核对本地费用并生成日、周、月报告。"""
import argparse,csv,fcntl,hashlib,io,json,os,re,subprocess,tempfile,time
import urllib.request, urllib.parse, http.client
from datetime import date,datetime,timezone
from pathlib import Path
from reconcile import compare

def query(service,sql):
    db="nexus_vectors" if service=="vectors" else "nexus"
    # Docker 内直接使用共享网络中的回环数据库，无需挂载宿主 Docker 套接字。
    if os.getenv("NEXUS_POD")=="1":
        port="19434" if os.getenv("NEXUS_JOB_POOL")=="1" else ("19433" if service=="vectors" else "19432")
        return subprocess.check_output(["psql","-h","127.0.0.1","-p",port,"-X","-qAt","-v","ON_ERROR_STOP=1","-U","nexus","-d",db],
            env={"PATH":os.environ["PATH"],"PGPASSWORD":os.environ["DB_PASSWORD"]},input=sql.encode(),timeout=30).decode().strip()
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

def template_csv(groups):
    """仅为已结束且缺少账单的生成账组生成空金额模板，拒绝公式和不可映射数据。"""
    out=io.StringIO(newline="")
    writer=csv.writer(out)
    writer.writerow(["project","day","model","kind","currency","usd"])
    for group in groups:
        if group["reason"]!="MISSING_INVOICE":continue
        model=group["model"]
        if (group["project"] not in (1,2) or not model or model=="unknown" or len(model)>80
            or model!=model.strip() or not model.isprintable() or model.startswith(("=","+","-","@"))):
            raise ValueError("包含无法直接映射的账组，请先人工核对项目和模型")
        writer.writerow([group["project"],group["day"],model,"chat","USD",""])
    return out.getvalue()


def pending(template=None):
    report=json.loads(query("db",preview_sql([])))
    groups=report["pending_groups"]
    if template:
        content=template_csv(groups)
        with template.open("x",encoding="utf-8",newline="") as out:
            out.write(content)
    print(json.dumps({"requests":sum(g["requests"] for g in groups),"pending_groups":groups},ensure_ascii=False))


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

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None

def pull():
    # 只访问本机显式配置的标准账单导出地址。专用只读凭据绝不随重定向外发。
    url=os.environ["NEXUS_INVOICE_URL"]
    parsed=urllib.parse.urlsplit(url)
    if parsed.scheme!="https" or not parsed.hostname or parsed.username is not None or parsed.fragment or parsed.query:
        raise ValueError("账单来源必须为无内嵌凭据的 HTTPS 地址")
    token=os.getenv("NEXUS_INVOICE_TOKEN")
    if not token:raise ValueError("缺少只读账单凭据")
    req=urllib.request.Request(url,headers={"Authorization":"Bearer "+token,"Accept":"text/csv"})
    with urllib.request.build_opener(NoRedirect).open(req,timeout=15) as res:
        if res.status!=200 or res.headers.get_content_type()!="text/csv":raise ValueError("账单响应不符合契约")
        raw=res.read(8*1024*1024+1)
    if len(raw)>8*1024*1024:raise ValueError("账单超过单批上限")
    with tempfile.NamedTemporaryFile(dir=".local") as f:
        f.write(raw);f.flush()
        path=Path(f.name)
        rows,digest=payload(path)
        check=json.loads(query("db",preview_sql(rows)))
        if check["conflicts"]:raise ValueError("已存在不同金额")
        if any(r["day"]>=datetime.now(timezone.utc).date().isoformat() for r in rows):raise ValueError("自动导入仅接受已结束的账期")
        if check["new"]:export(path)
        print("已同步供应商账单",digest,check["new"],flush=True)

def record_sync(state):
    if state not in ("disabled","ok","failed"):raise ValueError("账单同步状态不合法")
    try:
        query("db",f"""insert into invoice_sync(state,success) values('{state}',case when '{state}'='ok' then now() end)
        on conflict(singleton) do update set state=excluded.state,checked=now(),success=coalesce(excluded.success,invoice_sync.success)""")
    except (subprocess.SubprocessError,OSError):print("同步状态暂不可用",flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file",nargs="?",type=Path)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--pending",action="store_true",help="只读列出生成账待核分组和缺失依据")
    parser.add_argument("--template",type=Path,help="配合 --pending 新建缺账单 CSV 模板，金额留空")
    mode.add_argument("--preview",action="store_true",help="只读核对 CSV，已有金额冲突时退出码为 2")
    mode.add_argument("--watch",action="store_true")
    args=parser.parse_args()
    if args.template and not args.pending:parser.error("导出模板必须指定 --pending")
    if (args.watch or args.pending) and args.file:parser.error("定时同步和待核查询不接受导入文件")
    if args.pending:
        os.umask(0o077)
        pending(args.template)
        raise SystemExit(0)
    if args.preview:
        if not args.file:parser.error("预检需要 CSV 文件")
        raise SystemExit(preview(args.file))
    if args.watch:
        next_pull=0
        if not os.getenv('NEXUS_INVOICE_URL'):record_sync('disabled')
        while True:
            if os.getenv("NEXUS_INVOICE_URL") and time.monotonic()>=next_pull:
                try:
                    pull()
                    record_sync('ok')
                    next_pull=time.monotonic()+3600
                except (subprocess.SubprocessError,ValueError,OSError,csv.Error,http.client.HTTPException):
                    record_sync("failed")
                    print("供应商账单同步失败，保留既有账单，五分钟后重试",flush=True)
                    next_pull=time.monotonic()+300
            try:export()
            except (subprocess.SubprocessError,ValueError,OSError):
                print("账本同步暂不可用，保留原报告",flush=True)
            time.sleep(60)
    else:export(args.file)
