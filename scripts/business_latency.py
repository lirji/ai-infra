"""比较同一批已发布文档的冷、热缓存。仅在常驻合成栈持有独占锁时执行。"""
import json
import uuid
from business_ledger import require
from sandbox import ROOT

# 在模型容器内切换临时表，避免跨 Docker 文件系统共享 SQLite 锁。
CACHE = """import sqlite3,sys
db=sqlite3.connect("file:/memo/synthetic.db?mode=rw",uri=True)
name=sys.argv[1]
assert len(name)==38 and name.startswith("saved_") and name[6:].isalnum()
with db:
    db.execute("begin immediate")
    if sys.argv[2]=="start":
        assert not db.execute("select count(*) from sqlite_master where type='table' and name glob 'saved_*'").fetchone()[0]
        db.execute("alter table scores rename to "+name)
        db.execute("create table scores (digest blob primary key, payload text not null)")
    else:
        assert db.execute("select count(*) from sqlite_master where type='table' and name=?",(name,)).fetchone()[0]==1
        db.execute("drop table scores")
        db.execute("alter table "+name+" rename to scores")
"""


def compare(docker,containers,home,rounds=1):
    """每轮从空表开始。单轮保持旧接口，多轮必须逐轮通过且排序一致。"""
    def failures():
        return docker("logs",containers["knowledge_text"]).count("rerank failed; preserving initial retrieval order")
    initial=failures()
    results=[]
    for _ in range(rounds):
        report=measure(docker,containers,home)
        require(failures()==initial,"重排发生降级，结果不计入评测")
        require(not results or report["rankingDigest"]==results[0]["rankingDigest"],"跨轮排序或索引发生变化")
        results.append(report)
    if rounds==1:return results[0]
    return dict(rounds=results,targetMet=all(item["targetMet"] for item in results))


def measure(docker,containers,home):
    token=next(v.split("=",1)[1] for v in (home/"chat.env").read_text().splitlines()
               if v.startswith("INTERNAL_JWT_SECRET="))
    marker="saved_"+uuid.uuid4().hex
    def switch(action):
        docker("exec",containers["rank"],"python","-S","-c",CACHE,marker,action)
    script=(ROOT/"tests/business/latency.py").read_text()
    switch("start")
    try:
        report=json.loads(docker("exec","-i",containers["index"],"python","-c",script,data=token,timeout=240))
        cold,warm=report["cold"],report["warm"]
        require(cold["hits"]==0 and warm["hits"]==warm["requests"],"缓存状态不符")
        require(cold["requests"]==warm["requests"] and cold["rerankPairs"]>0 and warm["rerankPairs"]==0,
                "冷热重排工作量异常")
        require(cold["cases"]==warm["cases"]>=48 and cold["mrr"]==warm["mrr"]>=.90
                and cold["recall3"]==warm["recall3"]>=.95,"冷热质量不一致")
        report["targetMet"]=cold["p95Ms"]<=300 and warm["p95Ms"]<=50
        return report
    finally:
        switch("restore")
