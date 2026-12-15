"""固定合成样本。只用公开常识与自造数值，生成器不访问外部业务数据。"""
from itertools import product
import json, hashlib
from pathlib import Path

def cases():
    rows=[]
    def add(group,prompt,answer):
        rows.append(dict(group=group,prompt=prompt,answer=str(answer)))
    for i in range(50):
        a,b=i+7,i%7+2
        add("日常问答",f"{a}打铅笔有几支",12*a)
        add("日常问答",f"{a}周加{b}天是几天",7*a+b)
        add("日常问答",f"{a}元购物付100找回几元",100-a)
        add("日常问答",f"零下{a}度升{b}度后几度",b-a)
        add("数学逻辑",f"{a}×{b}+{a}",a*b+a)
        add("数学逻辑",f"从{a}人选2人有几种组合",a*(a-1)//2)
        add("数学逻辑",f"3x+{b}={3*a+b}，x为几",a)
        add("数学逻辑",f"1至{a}含首尾有几个{b}的倍数",a//b)
        add("Java",f"Java int 表达式 {a} >>> {b} 的值",a>>b)
        add("Java",f"Java Integer.bitCount({a})",a.bit_count())
        add("Java",f"Java IntStream.range({b},{a+3}).count()",a+3-b)
        add("Java",f"Java String.valueOf({a*23}).length()",len(str(a*23)))
        add("SQL",f"表有{a}行其中c列有{b}个NULL，count(c)为几",a-b)
        add("SQL",f"{a}行与{b}行cross join有几行",a*b)
        add("SQL",f"有{a}行，LIMIT {b} OFFSET 4 返回几行",min(a-4,b))
        add("分布式",f"{a}节点过半选举最少票数",a//2+1)
        add("分布式",f"Kafka有{a}个分区，{a+b}个同组消费者至少空闲几个",b)
        add("分布式",f"{a}个独立任务均分给{b}台机器，最大负载最少几个", (a+b-1)//b)
        add("摘要",f"仅概括净变化：期初{a+10}件，上午入库{a}件，下午出库{b}件",a-b)
        add("摘要",f"总结今日故障分钟数：昨日中断30分钟，今日先停{a}分钟恢复，后又停{b}分钟",a+b)
        add("信息提取",f"日志 ts={a+90} id={a*3} ms={b}，提取id",a*3)
        add("信息提取",f"发货{a}箱，单号{a+654}，退回{b}箱，提取单号",a+654)
        add("多轮",f"记录库存{a}件。补充{b}件。",a+b)
        add("多轮",f"记录库存{a+30}件。卖出{b}件。",a+30-b)
    topics=[x+y for x,y in product("请求 会话 文本 事件 资源 服务 内容 节点 日志 缓存 作业 任务 消息 数据 租户 模型 向量 网络 容器 连接 进程 线程 文件 对象 事务".split(),"隔离 复制 迁移 调度 压缩 追踪 监控 同步 路由 恢复".split())]
    for i,t in enumerate(topics):
        q=f"什么是{t}？"
        add("语义缓存", [q,f"{t}是什么？"],1)
        neg=[f"什么是{topics[(i+1)%250]}？",f"什么不是{t}？",f"什么是{t}2.0？",f"什么是{t}？请举例",f"如何配置{t}？"][i%5]
        add("语义缓存",[q,neg],0)
    assert len({str(r["prompt"]) for r in rows})==len(rows)==1700
    return rows

def freeze():
    raw=json.dumps(cases(),ensure_ascii=False,separators=(",",":"))
    return raw,hashlib.sha256(raw.encode()).hexdigest()
if __name__=="__main__":
    raw,digest=freeze()
    Path(".local/corpus.json").write_text(raw)
    print(digest)
