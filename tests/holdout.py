"""独立格式与数值题。真实模型按题调用，所有答案严格判定，不把模型当裁判。"""
import json,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from trial import active_policy
from check import wait
from open_eval import ask

# 运行前固定样本、标准答案和放量建议条件。评测不自动更改常态策略。
CASES=[
 ("SQL","SQL 计算 COUNT(DISTINCT n)，n 依次为 4、4、8、NULL、9、NULL。",3),
 ("SQL","A表有键1、1、2，B表有键1、1、1。按键 LEFT JOIN 后有几行？",7),
 ("Java","Java 表达式 Math.floorDiv(-13, 4) 的值。",-4),
 ("Java","Java 表达式 Integer.numberOfTrailingZeros(40) 的值。",3),
 ("分布式","Raft 有9个投票节点，要保证仍能达成多数派最多能失去多少个节点？",4),
 ("分布式","Kafka 单分区 offset 为 7，8，9 均已成功处理。提交的下一个待读 offset 是多少？",10),
 ("数学逻辑","一个袋里红球3个蓝球4个。不放回抽两个均为红球的概率，写最简分数的分母。",7),
 ("数学逻辑","解 3×(x-7)=48，求 x。",23),
 ("摘要","总结本月净变化：去年增加28，本月新增40又取消53，下月预计新增9。",-13),
 ("信息提取","提取字段 city、count、note：苏州共有十七箱，备注未填写。未知值用 null。",{"city":"苏州","count":17,"note":None}),
 ("信息提取","提取字段 paid、amount：发票金额240元，尚未支付。paid 用布尔值。",{"paid":False,"amount":240}),
 ("信息提取","按原顺序提取下列编号，保留前导零和重复，返回字符串数组：003、051、003。",["003","051","003"])]

def unique(pairs):
    result=dict(pairs)
    if len(result)!=len(pairs):raise ValueError("重复键")
    return result

def matches(text,expected):
    try:
        actual=json.loads(text,object_pairs_hook=unique)
        return json.dumps(actual,sort_keys=True,allow_nan=False)==json.dumps(expected,sort_keys=True)
    except (ValueError,RecursionError):return False

def evaluate(api,mini,full):
    folder=Path(".local")/("holdout-"+str(time.time_ns()))
    folder.mkdir(mode=0o700)
    print(folder,flush=True)
    def one(i):
        group,q,expected=CASES[i]
        prompt=q+(" 仅输出一个十进制整数。" if type(expected)==int else " 仅输出标准 JSON，不要代码块。")
        variants=[("mini",mini),("full",full),("auto",full)]
        row=dict(category=group,question=prompt,expected=expected)
        for name,key in variants[i%3:]+variants[:i%3]:
            r=ask(api,key,prompt,name=="auto")
            r["pass"]=matches(r["answer"],expected)
            row[name]=r
            (folder/f"{i}.json").write_text(json.dumps(row,ensure_ascii=False))
            if name!="auto":assert r["model"]==("gpt-4.1" if name=="full" else "gpt-4.1-mini")
            else:
                wait(lambda:any(x["id"]==r["rid"] for x in api("/platform")["decisions"]))
                d=next(x for x in api("/platform")["decisions"] if x["id"]==r["rid"])
                assert d["evidence_run"]==policy["run"] and not d["reason"].startswith("shadow_")
                r["classified"]=d["category"]
        return row
    with active_policy(api) as policy:
        with ThreadPoolExecutor(3) as pool:rows=list(pool.map(one,range(len(CASES))))
        for row in rows:
            for k in ("mini","full","auto"):del row[k]["rid"]
        (folder/"report.json").write_text(json.dumps(rows,ensure_ascii=False,indent=2)+"\n")
        for k in ("mini","full","auto"):
            print(k,sum(r[k]["pass"] for r in rows),round(sum(r[k]["usd"] for r in rows),7))
        print("classification",sum(r["category"]==r["auto"]["classified"] for r in rows))
