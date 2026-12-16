"""本机研发专用。一次领取一个不可重复投递的快照，先双模型逐题基线，再有限灰度。"""
import sys,json,time,hashlib,urllib.error
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from live import api
from holdout import matches
from open_eval import ask
from trial import active_policy
from rollout import run
sys.path.insert(0,"scripts")
from billing import query
# 发布前冻结，在线题不能替换或删除这些题。
FIXED=[
 ("SQL","SELECT COUNT(x) 对数据 0,NULL,0,3,NULL 的结果是多少？",3),
 ("SQL","某列 n 取 1、2、NULL，WHERE n NOT IN (1,NULL) 后有几行？",0),
 ("Java","Java 中 -19 % 6 的结果？",-1),
 ("Java","Java 中 Integer.bitCount(255) 的结果？",8),
 ("分布式","11 个副本的多数写入至少需要几份确认？",6),
 ("分布式","三个独立任务耗时 6、8、5 秒，依次交给两个最早空闲的线程，需要几秒完成？",11),
 ("数学","从 1 到 80 有多少个数能同时被 4 和 6 整除？",6),
 ("数学","某商品先降价20%再提价25%，现价120元，原价多少元？",120),
 ("提取","从单据提取字符串编号字段 id 及整数数量 n。编号 0007，数量十。",{"id":"0007","n":10}),
 ("提取","提取颜色数组，保留顺序和重复。红、黄、红。",["红","黄","红"]),
 ("时序","库存原为17。先入库9件，出库7件，最后一次出库撤销。现有几件？",26),
 ("时序","只统计周三净变化。周二新增5，周三新增7并移除9，周四新增12。",-2),
 ("Java","Java int 表达式 7 ^ 3 的结果是多少？",4),
 ("SQL","SQL 查询 SELECT COUNT(*) FROM (VALUES (1),(1),(2)) t(x) WHERE x=1 返回多少？",2),
 ("分布式","消费者读取分区的 offset 20 到 25（含），仅 20 到 22 连续处理完成，下一待读 offset 是多少？",23),
 ("提取","取最新的版本号字段 version，历史为 3、11、7，按数值最大。",{"version":11})]
def process():
    if not __debug__:raise RuntimeError("必须保留核验")
    if not query('db',"select 1 from quality_job where project=1 and state='queued'"):return False
    if not api("/pulse")["billingActive"]:return False
    s=api()
    if not s["live"] or any(k["active"] for k in s["keys"]) or s["history"][0]["baseline"] or not api("/platform")["policy"]["shadow"]:return False
    raw=query("db","update quality_job set state='running' where project=1 and state='queued' returning json_build_array(id,cases)")
    if not raw:return False
    jid,extra=json.loads(raw)
    cases=FIXED+extra
    digest=hashlib.sha256(json.dumps(cases,sort_keys=True).encode()).hexdigest()
    report=dict(promptVersion=2,digest=digest,total=len(cases),rows=[],reason="执行中断，需核对账本")
    state="error"
    def evaluate(admin,mini,full):
        def measure(i,name,key):
            cat,q,expected=cases[i]
            fmt="只输出一个十进制整数，不要解释，不要对象。" if type(expected)==int else "仅输出标准 JSON "+("数组" if isinstance(expected,list) else "对象" if isinstance(expected,dict) else "标量")+"，不要代码块。"
            try:r=ask(admin,key,q+" "+fmt,auto=name=="auto")
            except urllib.error.HTTPError as err:
                # 出站状态未知时只保留网关凭据。不能把超时记为答错、补跑或保存响应正文。
                return dict(ok=False,transport=True,model=name,http=err.code,rid=err.headers.get("X-Request-Id"),answer="HTTP "+str(err.code))
            except (OSError,TimeoutError):
                return dict(ok=False,transport=True,model=name,http=None,rid=None,answer="连接中断，需查账")
            if name!="auto":assert r["model"]==("gpt-4.1" if name=="full" else "gpt-4.1-mini")
            r["ok"]=matches(r["answer"],expected)
            if r["ok"]:del r["answer"]
            else:r["answer"]=r["answer"][:500]
            return r
        def one(i):
            row=dict(index=i+1,category=cases[i][0],question=cases[i][1],expected=cases[i][2])
            for name,key in (("full",full),("mini",mini)):
                row[name]=measure(i,name,key)
                if row[name].get("transport"):break
            return row
        with ThreadPoolExecutor(3) as pool:
            for row in pool.map(one,range(len(cases))):report["rows"].append(row)
        if any(x.get(k,{}).get("transport") for x in report["rows"] for k in ("full","mini")):
            report.update(transport=True,reason="基线请求异常，暂停判分并核对账本")
            return
        scores={k:sum(r[k]["ok"] for r in report["rows"]) for k in ("full","mini")}
        report.update(scores)
        if min(scores.values())<len(cases)*.9:
            report["reason"]="基线未达 90%，跳过灰度"
            return
        with active_policy(admin):
            for i,row in enumerate(report["rows"]):
                r=row["auto"]=measure(i,"auto",full)
                if r.get("transport"):
                    report.update(transport=True,reason="灰度请求异常，已回退，需核对账本")
                    return
                if r["reason"].startswith("shadow_") or not r["ok"] and row["full"]["ok"]:
                    report["reason"]="候选退化或未进入灰度，已触发回退"
                    return
        report["auto"]=sum(r["auto"]["ok"] for r in report["rows"])
        report["reason"]="通过" if report["auto"]>=len(cases)*.9 else "灰度未达 90%"
    try:
        run(live=True,quality=evaluate)
        s=api()
        assert s["history"][0]["model"]=="gpt-4.1" and not s["history"][0]["baseline"] and api("/platform")["policy"]["shadow"]
        state="error" if report.get("transport") else "passed" if report["reason"]=="通过" else "blocked"
    finally:
        payload=json.dumps(report,ensure_ascii=False).encode().hex()
        query("db",f"update quality_job set state='{state}',finished=now(),report=convert_from(decode('{payload}','hex'),'utf8')::jsonb where id={int(jid)} and state='running'")
        print(jid,state,report["reason"],flush=True)
    return True
if __name__=="__main__":
    if sys.argv[1:]==["--submit"]:api("/ops/exam",dict(action="run"))
    elif sys.argv[1:]!=["--watch"]:raise SystemExit("指定 --submit 或 --watch")
    if "--watch" in sys.argv:
        while True:
            try:process()
            except Exception as exc:print("评测未完成，检查任务和账本",type(exc).__name__,flush=True)
            time.sleep(15)
    elif not process():raise SystemExit("任务排队中")
