"""离线拟合强弱模型成对结果。只输出影子建议制品，不修改路由或发送请求。"""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path

from business_gate import require, UUID

CATEGORIES = ("Java","SQL","分布式","摘要","信息提取","数学逻辑","业务场景","多轮","长上下文")


def eligible(r):
    return (r["auto"] is True and r["approvedPair"] is True and r["compatible"] is True
            and all(r[k] is False for k in ("explicit","tool","structured","highRisk","stream"))
            and r["category"] in CATEGORIES and all(type(r[k]) is int and r[k]>0 for k in ("strongNano","economyNano")))


def features(row):
    return [1,min(row["bytes"],8192)/8192,min(row["turns"],32)/32,
            *(int(row["category"]==category) for category in CATEGORIES)]


def score(weights,x):
    return 1/(1+math.exp(-sum(w*v for w,v in zip(weights,x))))


def train(plan,rows):
    require(0<len(rows)<=20000 and UUID.fullmatch(plan["evidence"]) and UUID.fullmatch(plan["evaluationRun"])
            and plan["strong"]!=plan["economy"] and plan["expires"]>plan["cutoff"],"无效计划")
    seen = set()
    partitions = {"train":[],"calibrate":[],"holdout":[]}
    families = {}
    upper = 0
    total = 0
    for r in rows:
        require(r["id"] not in seen and r["split"] in partitions and r["pair"]==[plan["strong"],plan["economy"]]
                and r["family"] and families.setdefault(r["family"],r["split"])==r["split"], "重复样本或跨集泄漏")
        seen.add(r["id"])
        if not eligible(r):
            continue
        require(type(r["turns"]) is int and 1<=r["turns"]<=32 and type(r["bytes"]) is int and r["bytes"]>=0
                and type(r["strongCorrect"]) is bool and type(r["economyCorrect"]) is bool,"特征或成对结论不完整")
        upper += max(0,r["strongNano"]-r["economyNano"])
        total += r["strongNano"]
        partitions[r["split"]].append(r)
    covered = sum(map(len,partitions.values()))
    report = dict(total=len(rows),eligible=covered,upperNano=upper,pricedStrongNano=total)
    if covered==0:
        return dict(report,status="NO_COVERAGE")
    train_rows,calibrate,holdout=partitions.values()
    require(all(partitions.values()) and max(r["at"] for r in train_rows)<min(r["at"] for r in calibrate)
            and max(r["at"] for r in calibrate)<min(r["at"] for r in holdout)
            and max(r["at"] for r in holdout)<=plan["cutoff"],"时间切分无效")
    samples=[(features(r),int(r["economyCorrect"])) for r in train_rows]
    weights=[0.]*(3+len(CATEGORIES))
    for _ in range(120):
        gradient=[0.]*len(weights)
        for x,y in samples:
            error=score(weights,x)-y
            for i,value in enumerate(x):
                gradient[i]+=error*value
        weights=[w-.5*(g/len(samples)+.01*w) for w,g in zip(weights,gradient)]
    bins=[[0,0] for _ in range(10)]
    for row in calibrate:
        bucket=bins[min(9,int(score(weights,features(row))*10))]
        bucket[0]+=1
        bucket[1]+=int(row["economyCorrect"])
    curve=[]
    for threshold in (.8,.9,.95,.99):
        selected=[r for r in holdout if score(weights,features(r))>=threshold]
        curve.append(dict(threshold=threshold,suggested=len(selected),
            qualityLoss=sum(r["strongCorrect"] and not r["economyCorrect"] for r in selected),
            savingsNano=sum(r["strongNano"]-r["economyNano"] for r in selected)))
    artifact={k:plan[k] for k in ("project","evidence","strong","economy","expires","evaluationRun","threshold")}
    require(plan["threshold"] in (.8,.9,.95,.99),"阈值须事前冻结")
    artifact.update(featureVersion=1,weights=weights,bins=bins,
        sourceDigest=sha256(json.dumps(train_rows+calibrate,sort_keys=True).encode()).hexdigest())
    return dict(report,status="SHADOW_ONLY",curve=curve,artifact=artifact)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset",type=Path)
    data=json.loads(parser.parse_args().dataset.read_text())
    print(json.dumps(train(data["plan"],data["rows"]),allow_nan=False))
