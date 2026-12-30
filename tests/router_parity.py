"""训练器生成临时向量，由真实网关分类器按相同权重重算。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0,"scripts")
from router_pilot import CATEGORIES, features, score


def cases():
    weights = [1.5, .25, .125] + [i/32 for i in range(len(CATEGORIES))]
    for category in CATEGORIES:
        for n, turns in ((0,1),(1,1),(3,2),(8191,31),(8192,32),(8193,33),(16384,64)):
            content = "文"*(n//3)+"x"*(n%3)
            x = features(dict(bytes=len(content.encode()), turns=turns, category=category))
            probability = score(weights,x)
            for delta in (-1e-10,1e-10):
                yield dict(category=category,content=content,turns=turns,weights=weights,
                           threshold=probability+delta,economy=delta<0)
    # logit 为 0 时两端恰为 0.5，单测比较符。另用合法阈值 1 测饱和。
    for bias, threshold in ((0,.5),(50,1)):
        yield dict(category="SQL",content="",turns=1,weights=[bias]+[0]*11,
                   threshold=threshold,economy=True)


with tempfile.TemporaryDirectory() as directory:
    path = Path(directory)/"vectors.json"
    vectors = list(cases())
    path.write_text(json.dumps(vectors))
    subprocess.run(["go","test","-count=1","-run","^TestRouterParity$","."], cwd="gateway",
                   env=dict(os.environ,NEXUS_PARITY_FILE=str(path.resolve())),check=True)
    print("Python 与 Go 路由向量通过",len(vectors))
