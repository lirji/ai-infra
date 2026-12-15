"""按 UTC 日、项目、模型、用途和币种核对导出的 OpenAI 账单。只读，绝不修改费用。"""
from collections import defaultdict
from decimal import Decimal
import argparse,csv,json,sys
from datetime import date

def compare(ledger,invoice):
    totals=defaultdict(lambda:dict(estimate=Decimal(0),unknown=0,held=Decimal(0),invoiced=None))
    seen=set()
    def key(row):
        item=(date.fromisoformat(row["day"]).isoformat(),int(row["project"]),row["model"],row["kind"],row["currency"])
        if item[4]!="USD" or item[3] not in ("chat","embedding") or not item[2]:raise ValueError("未知账单格式")
        return item
    def amount(n):
        v=Decimal(str(n))
        if not v.is_finite() or v<0:raise ValueError("要求非负金额")
        return v
    for row in ledger:
        identity=(row["kind"],row["request_id"])
        if identity in seen:raise ValueError("请求重复")
        seen.add(identity)
        r=totals[key(row)]
        if row.get("estimated_usd") is None:
            r["unknown"]+=1
            r["held"]+=amount(row.get("held_usd") or 0)
        else:r["estimate"]+=amount(row["estimated_usd"])
    local=set(totals)
    for row in invoice:
        r=totals[key(row)]
        if r["invoiced"] is not None:raise ValueError("请先按日、项目、模型和用途合并账单")
        r["invoiced"]=amount(row["usd"])
    for group,r in sorted(totals.items()):
        delta=None if r["invoiced"] is None or group not in local or r["unknown"] else r["invoiced"]-r["estimate"]
        yield dict(group=group,**r,delta=delta,status="incomplete" if delta is None else "difference" if delta else "matched")

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("ledger")
    parser.add_argument("invoice")
    args=parser.parse_args()
    with open(args.ledger) as a,open(args.invoice,newline="") as b:
        rows=list(compare(json.load(a,parse_float=Decimal),csv.DictReader(b)))
    print(json.dumps(rows,default=str,ensure_ascii=False,indent=2))
    sys.exit(0 if rows and all(r["status"]=="matched" for r in rows) else 1)
