"""独立提取场景小流量闸门。绝不把通过单场景的成绩用于全场景发布。"""
import json,sys
from pathlib import Path
from rollout import run
from trial import active_policy
from open_eval import ask
from holdout import matches
from concurrent.futures import ThreadPoolExecutor
from live import api
CASES=[
 ("提取邮编字段 zip，保留开头零。邮编 00183。",{"zip":"00183"}),
 ("提取温度数值字段 c（整数），负三摄氏度。",{"c":-3}),
 ("提取整数金额字段 usd。退款 26 美元。",{"usd":26}),
 ("提取字段 paid（布尔值）。该订单已付款。",{"paid":True}),
 ("提取字段 owner。尚未确定，未知用 null。",{"owner":None}),
 ("提取字段 code。编号为 A-77。",{"code":"A-77"}),
 ("提取字段 stock。库存已全部售罄，数量为零。",{"stock":0}),
 ("提取字段 city 与 n。南京有八件。",{"city":"南京","n":8}),
 ("提取字段 score。得分 9.5。",{"score":9.5}),
 ("提取字段 unit。净重为 2 kg。",{"unit":"kg"})]
def evaluate(admin,mini,full):
    def test(i,k,auto=False):
        q,expected=CASES[i]
        r=ask(admin,k,q+" 只给 JSON 对象，不用代码块。",auto)
        if not auto and r["model"]!=("gpt-4.1" if k==full else "gpt-4.1-mini"):raise RuntimeError("基线模型不匹配")
        r["correct"]=matches(r.pop("answer"),expected)
        return r
    def one(i):return dict(full=test(i,full),mini=test(i,mini))
    with ThreadPoolExecutor(2) as pool:rows=list(pool.map(one,range(len(CASES))))
    report["rows"]=rows
    if not all(x["full"]["correct"] and x["mini"]["correct"] for x in rows):
        report["decision"]="baseline_blocked"
        return
    with active_policy(admin):
        for i,row in enumerate(rows):
            r=row["auto"]=test(i,full,True)
            if not r["correct"] or r["reason"] not in ("economy","quality","latency","complex"):
                report["decision"]="rollback"
                return
    report["decision"]="trial_only"
if __name__=="__main__":
    if sys.argv[1:]!=["--live"]:raise SystemExit("需显式 --live")
    report={"category":"提取","decision":"error"}
    try:run(live=True,quality=evaluate)
    finally:
        report["restored"]=api("/platform")["policy"]["shadow"] and api()["history"][0]["model"]=="gpt-4.1" and not api()["history"][0]["baseline"]
        print(report["decision"],report["restored"])
        Path(".local/extraction-canary.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
        assert report["restored"]
