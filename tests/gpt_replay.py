"""离线复核本地 JSONL。按原顺序重建提示、召回、四臂及日账。需要临时 PostgreSQL，无供应商调用。"""
import argparse
from hashlib import sha256
from pathlib import Path
import sys
sys.path.insert(0,"scripts")
from gpt_scenarios import MINI,FULL,scenarios
from v9_evaluation import digest,integer,require,token
from v9_readiness import parse,read


class Replay:
    """只消费指定记录，不对漏项补发请求。文件摘要须从独立保管的记录取得。"""
    def __init__(self,raw,pin):
        require(sha256(raw).hexdigest()==pin)
        self.rows=[parse(line) for line in raw.splitlines()]
        self.cursor=0
        self.total=0
        self.calls=[]
        self.used=set()
        self.base={MINI:"",FULL:""}
        self.record(dict(event="GATE",expected=412,revision=2))

    def take(self,event):
        require(self.cursor<len(self.rows))
        row=self.rows[self.cursor]
        self.cursor+=1
        require(row["event"]==event)
        return row

    def record(self,data):
        require(digest(self.take(data["event"]))==digest(data))

    def admin(self,path):
        require(path=="/governance/daily")
        return self.rows[self.cursor]["daily"]

    def ask(self,label,model,prompt,fault=False):
        start=self.take("START")
        intent=token(start["intent"])
        require(intent not in self.used)
        self.used.add(intent)
        body=dict(model="nexus-chat",messages=[dict(role="user",content=prompt)],max_tokens=160)
        require(start==dict(event="START",label=label,model=model,fault=fault,intent=intent,inputDigest=digest(body)))
        got=self.take("RESPONSE")
        row=self.take("LEDGER")
        request=token(got["request"])
        require(request not in self.used and got["intent"]==row["intent"]==intent)
        self.used.add(request)
        require(row["label"]==label and row["injected"] is fault and row["model"]==model)
        require(row["request"]==request and row["ms"]==integer(got["ms"]))
        require(row["revision"]==2 and got["revision"]=="2" and row["status"]==got["status"])
        if fault:
            require("answer" not in got and "cached" not in row)
            require(row["status"] in (502,503) and row["nano"] is row["inputs"] is row["outputs"] is None)
        else:
            require(row["status"]==200 and isinstance(got.get("answer"),str) and got["answer"].strip())
            # 旧回执均为短题，无缓存命中。计价按本项目试验时登记的纳美元价格。
            cached=integer(row.get("cached",0))
            require(cached<=integer(row["inputs"],1))
            cost=(400*row["inputs"]-300*cached+1600*integer(row["outputs"],1))*(5 if model==FULL else 1)
            require(integer(row["nano"])==cost)
            self.total+=cost
        self.calls.append(row)
        return got.get("answer","").strip()

    def verify(self):
        scenarios(self)
        require(self.cursor==len(self.rows))
        return self.rows[-1]


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt",type=Path)
    parser.add_argument("--sha256",required=True)
    args=parser.parse_args()
    report=Replay(read(args.receipt),args.sha256).verify()
    print(report["decision"],report["results"]["D07"])
