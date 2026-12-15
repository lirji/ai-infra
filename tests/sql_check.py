"""仅执行仓库内固定 VALUES 查询作为答案。模型输出只按整数解析，永远不拼入 SQL。"""
import concurrent.futures as cf
import json,subprocess,time
from pathlib import Path
from check import wait
from live import api
from open_eval import ask
from holdout import matches

PROFILE=json.loads((Path(__file__).resolve().parents[1]/"nexus-console/sql-profile.json").read_text())
QUERIES=[
 "SELECT COUNT(DISTINCT n) FROM (VALUES (4),(4),(8),(NULL),(9),(NULL)) t(n)",
 "SELECT COUNT(*) FROM (VALUES(1),(1),(2)) a(k) LEFT JOIN (VALUES(1),(1),(1)) b(k) USING(k)",
 "SELECT COUNT(b.k) FROM (VALUES(1),(1),(2),(3)) a(k) LEFT JOIN (VALUES(1),(1),(2)) b(k) USING(k)",
 "SELECT COUNT(*) FROM (VALUES(5),(NULL),(5),(8)) a(k) FULL JOIN (VALUES(5),(NULL),(7)) b(k) USING(k)",
 "SELECT COUNT(*) FROM (VALUES(1),(2),(NULL)) a(k) WHERE k NOT IN (3,NULL)",
 "SELECT COUNT(DISTINCT COALESCE(n,0)) FROM (VALUES(NULL),(0),(4),(4),(-1)) t(n)",
 "SELECT SUM(a.n) FROM (VALUES(1,4),(1,7),(2,3)) a(k,n) LEFT JOIN (VALUES(1),(1),(3)) b(k) USING(k)",
 "SELECT COUNT(*) FROM (SELECT k FROM (VALUES(NULL),(1),(1),(2),(NULL)) t(k) GROUP BY k HAVING COUNT(*)>1) g"]
def reference():
    sql="begin read only;set local statement_timeout='2s';"+";".join(QUERIES)+";rollback;"
    out=subprocess.check_output(["docker","compose","exec","-T","db","psql","-X","-qAt","-v","ON_ERROR_STOP=1","-U","nexus","-d","nexus"],input=sql.encode())
    values=list(map(int,out.splitlines()))
    assert len(values)==len(QUERIES)
    return values

def run():
    if not __debug__:raise RuntimeError("不可关闭断言")
    project=api()
    assert project["live"] and project["history"][0]["model"]=="gpt-4.1" and not project["history"][0]["baseline"]
    expected=reference()
    folder=Path(".local")/("sql-"+str(time.time_ns()))
    folder.mkdir(mode=0o700)
    print(folder,flush=True)
    key=api("/keys",dict(label="只读 SQL 参考答案",hours=1))
    def one(i):
        row=dict(sql=QUERIES[i],expected=expected[i])
        for name in (("plain","guided") if i%2==0 else ("guided","plain")):
            r=ask(api,key,PROFILE["prefix"]+QUERIES[i],system=PROFILE["system"] if name=="guided" else None,allow_length=True)
            assert r["model"]=="gpt-4.1"
            r["pass"]=r["finish"]=="stop" and matches(r["answer"],expected[i])
            row[name]=r
            (folder/f"{i}.json").write_text(json.dumps(row,ensure_ascii=False))
        del row["plain"]["rid"],row["guided"]["rid"]
        return row
    try:
        wait(lambda:len([n for n in api("/platform")["nodes"] if n["online"] and n["version"]>=key["version"]])==2)
        with cf.ThreadPoolExecutor(3) as pool:rows=list(pool.map(one,range(len(QUERIES))))
        (folder/"report.json").write_text(json.dumps(rows,ensure_ascii=False,indent=2)+"\n")
        for name in ("plain","guided"):
            print(name,sum(r[name]["pass"] for r in rows),round(sum(r[name]["usd"] for r in rows),7))
    finally:
        api("/keys/"+key["id"]+"/revoke",{})

if __name__=="__main__":run()
