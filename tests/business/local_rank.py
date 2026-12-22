"""离线双模型，分开统计编码和交叉编码器的真实开销。"""
import json
import time
import hashlib
import sqlite3
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
# 小批推理仅使用一层并行，避免 BLAS 按宿主机核心数为每层创建工作线程。
import os
os.environ["OPENBLAS_NUM_THREADS"]="1"
os.environ["OMP_NUM_THREADS"]="1"
import torch
from transformers import AutoModel, AutoModelForSequenceClassification, AutoTokenizer

torch.set_num_threads(1)


def load(path, factory):
    tokenizer = AutoTokenizer.from_pretrained(path,local_files_only=True,trust_remote_code=False)
    model = factory.from_pretrained(path,local_files_only=True,use_safetensors=True,trust_remote_code=False)
    # 只复制每次前向都会访问的全连接权重，避免在内存压力下反复从宿主挂载分页读取。
    # 大词表仍按需映射，保持原始浮点精度。
    for layer in model.modules():
        if isinstance(layer,torch.nn.Linear):
            layer.weight=torch.nn.Parameter(layer.weight.detach().clone(),requires_grad=False)
    return tokenizer,model.eval()


embed, encoder = load("/embed",AutoModel)
rank, scorer = load("/rank",AutoModelForSequenceClassification)
stats = dict(embeddings=0,reranks=0,tokens=0,embeddingMs=0,rerankMs=0,embeddingHits=0,rerankHits=0,rerankPairs=0)
# 仅用于本机合成题。权重由启动器钉死，分词与实现变化自动隔离。缓存不保存用户文本或身份。
version=hashlib.sha256(Path(__file__).read_bytes())
for folder in ("/embed","/rank"):
    for path in sorted(Path(folder).glob("*")):
        if path.is_file() and path.suffix in (".json",".txt",".model",".safetensors"):
            version.update(path.name.encode())
            with path.open("rb") as source:
                for part in iter(lambda:source.read(4194304),b""):
                    version.update(part)
memo=sqlite3.connect("/memo/synthetic.db")
# 仅限可重算的合成模型结果。事务仍逐次提交，WAL 避免每道题反复创建和同步回滚日志。
memo.execute("pragma journal_mode=WAL")
memo.execute("pragma synchronous=NORMAL")
memo.execute("create table if not exists scores (digest blob primary key, payload text not null)")


def predict(body,kind,compute):
    key=hashlib.sha256(version.digest()+kind.encode()+json.dumps(body,sort_keys=True).encode()).digest()
    cached=memo.execute("select payload from scores where digest=?",(key,)).fetchone()
    if cached:
        stats[kind+"Hits"]+=1
        return json.loads(cached[0])
    result=compute()
    with memo:
        memo.execute("insert into scores values(?,?)",(key,json.dumps(result,allow_nan=False)))
        memo.execute("delete from scores where rowid <= (select max(rowid)-2048 from scores)")
    return result


class Model(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def reply(self,payload):
        data=json.dumps(payload,allow_nan=False).encode()
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply(stats)

    @torch.inference_mode()
    def do_POST(self):
        size=int(self.headers["Content-Length"])
        if not 0<size<=131072:
            return self.send_error(413)
        body=json.loads(self.rfile.read(size))
        start=time.monotonic()
        if self.path=="/v1/embeddings":
            def encode():
                texts=body["input"]
                inputs=embed([texts] if isinstance(texts,str) else texts,padding=True,
                             truncation=True,max_length=512,return_tensors="pt")
                vectors=torch.nn.functional.normalize(encoder(**inputs).last_hidden_state[:,0],dim=1)
                return vectors.tolist(),int(inputs.attention_mask.sum())
            vectors,count=predict(body,"embedding",encode)
            stats["embeddings"]+=1
            stats["tokens"]+=count
            stats["embeddingMs"]+=round(1000*(time.monotonic()-start))
            return self.reply(dict(model=body["model"],object="list",usage=dict(prompt_tokens=count,total_tokens=count),
                              data=[dict(index=i,embedding=v,object="embedding") for i,v in enumerate(vectors)]))
        if self.path=="/v1/rerank":
            # 每个问句与文档共同编码，限制峰值批大小。
            docs=body["documents"]
            def score():
                stats["rerankPairs"]+=len(docs)
                scores=[]
                for start_at in range(0,len(docs),8):
                    chunk=docs[start_at:start_at+8]
                    inputs=rank([body["query"]]*len(chunk),chunk,padding=True,truncation=True,max_length=512,return_tensors="pt")
                    scores.extend(scorer(**inputs).logits.flatten().sigmoid().tolist())
                return scores
            scores=predict(body,"rerank",score)
            stats["reranks"]+=1
            stats["rerankMs"]+=round(1000*(time.monotonic()-start))
            indices=sorted(range(len(scores)),key=scores.__getitem__,reverse=True)
            return self.reply(dict(results=[dict(index=i,relevance_score=scores[i]) for i in indices[:body["top_n"]]]))
        self.send_error(404)


# 就绪前初始化算子和分词器，不写入任何分数或请求计数。
with torch.inference_mode():
    encoder(**embed("初始化",return_tensors="pt"))
    scorer(**rank("初始化","模型",return_tensors="pt"))
HTTPServer(("127.0.0.1",19109),Model).serve_forever()
