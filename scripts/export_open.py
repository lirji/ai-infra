"""复核本次逐项费用并导出公开题目的匿名评审包。只接受本仓库固定题目。"""
from pathlib import Path
import json,sys,uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tests"))
from open_eval import CASES
from live import api

def export(folder):
    if not __debug__:raise RuntimeError("需要开启断言")
    seen=set()
    rows=[]
    for i,(category,q,rubric) in enumerate(CASES):
        d=json.loads((folder/f"{i}.json").read_text())
        assert (d["category"],d["question"],d["rubric"])==(category,q,rubric)
        for k in ("mini","full","auto","forward","reverse"):
            item=d[k]
            rid=str(uuid.UUID(item.pop("rid")))
            assert rid not in seen
            seen.add(rid)
            u=api("?trace="+rid)["usage"][0]
            assert u["id"]==rid and u["provider"]=="openai" and u["outcome"]=="SUCCEEDED"
            assert u["model"]==item["model"] and u["estimated_usd"]==item["usd"]
            if k in ("forward","reverse"):
                assert u["model"]=="gpt-4.1"
                assert all(type(n)==int and 0<=n<=2 for n in item["scores"].values())
                assert set(item["scores"])=={"mini","auto","full"}
        rows.append(d)
    print(json.dumps(rows,ensure_ascii=False,indent=2))

if __name__=="__main__":export(Path(sys.argv[1]))
