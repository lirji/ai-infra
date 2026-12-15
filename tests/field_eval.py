"""独立挑战集。仅发送公开任务及本项目自测的去标识数值，不发送业务正文、密钥或请求号。"""
import hashlib,json,random,sqlite3,subprocess,sys,tempfile,math,uuid,re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from scale_eval import cases as legacy,execute
from open_eval import ask,CASES
sys.path.insert(0,"scripts")
from billing import query

def java(expressions):
    # 只允许算术表达式。逐个词法单元做正向限制，不执行模型提供的类、函数或脚本。
    if not all(len(e)<=160 and re.fullmatch(r'(?:[0-9()+*%&|^~ ,<>?:/=-]|x|y|Math\.(?:min|max|abs|floorDiv|floorMod)|Integer\.(?:bitCount|numberOfTrailingZeros))+',e) and not re.search(r'\+\+|--|<<<?<|//|/[*]|[*]/|(?<![<>=])=(?!=)',e) for e in expressions):raise ValueError("Java 表达式超出安全子集")
    parts=["class Oracle{public static void main(String[] a){int x=Integer.parseInt(a[0]),y=Integer.parseInt(a[1]);"]
    parts.extend("System.out.println("+e+");" for e in expressions)
    with tempfile.TemporaryDirectory() as tmp:
        source=Path(tmp)/"Oracle.java"
        source.write_text("".join(parts)+"}}")
        subprocess.run(["javac","-proc:none","-J-Xmx128m",str(source)],timeout=20,check=True,capture_output=True)
        def run(x,y):
            return list(map(int,subprocess.check_output(["java","-Xmx32m","-cp",tmp,"Oracle",str(x),str(y)],timeout=6).split()))
        return run(1,2) if len(expressions)>50 else [run(x,y) for x,y in [(-8,3),(0,1),(15,4),(23,7),(-31,6)]]

def create():
    rng=random.Random(398124)
    rows=[]
    def add(group,prompt,answer):rows.append(dict(group=group,prompt=prompt,answer=int(answer)))
    expr=[]
    for i in range(1500):
        x,y,z=rng.randint(-40,80),rng.randint(2,13),i+7
        a=rng.choice([f"({x} ^ {z})",f"({z} % {y})",f"Math.min({x},{z})",f"({z} & {y})",f"({z} - {x})"])
        expr.append(rng.choice([f"Math.floorMod({a},{y})",f"Integer.bitCount({a})",f"({a} * {y})",f"Math.floorDiv({a},{y})",f"({a} << 1)"] ))
        if str(z) not in expr[-1]:raise ValueError("重复")
    for e,v in zip(expr,java(expr),strict=True):add("Java","Java 求值 "+e,v)
    db=sqlite3.connect(":memory:")
    for i in range(1500):
        xs=[rng.randint(-5,12) for _ in range(5)]+[i+20]
        rng.shuffle(xs)
        t="WITH t(k,v) AS (VALUES "+",".join(f"({rng.randrange(3)},{x})" for x in xs)+",(2,NULL)) "
        sql=t+rng.choice(["SELECT sum(s) FROM (SELECT max(v) s FROM t GROUP BY k)","SELECT count(*) FROM t a LEFT JOIN t b ON a.k=b.k AND b.v<a.v","SELECT count(*) FROM t WHERE v>(SELECT avg(v) FROM t)","SELECT sum(v) FROM (SELECT DISTINCT v FROM t)","SELECT count(*) FROM (SELECT k FROM t GROUP BY k HAVING count(v)>1)","SELECT sum(coalesce(v,k)) FROM t WHERE k<>0"])
        add("SQL",sql,db.execute(sql).fetchone()[0])
    for i in range(1000):
        jobs=[rng.randint(1,40) for _ in range(9)]
        n=rng.randint(2,5)
        slots=[0]*n
        for j in jobs:slots[slots.index(min(slots))]+=j
        add("分布式",f"{n}个空闲执行器，队列耗时{jobs}，按顺序交给最早空闲者，最晚完成时间",max(slots))
        weights=[rng.randint(1,12) for _ in range(8)]
        cap=rng.randint(10,36)
        ways=[1]+[0]*cap
        for w in weights:
            for j in range(cap,w-1,-1):ways[j]+=ways[j-w]
        add("数学逻辑",f"每个位置最多选一次，{weights}子集和为{cap}的方案数",ways[-1])
        amounts=rng.sample(range(100,900),4)
        add("多轮",[f"账户{i}初始余额{amounts[0]}，额度{amounts[1]}",f"先存{amounts[2]}再申请扣{amounts[3]}，余额不足拒绝整笔，余额多少"],amounts[0]+amounts[2]-(amounts[3] if amounts[0]+amounts[2]>=amounts[3] else 0))
        data=list(zip(rng.sample(range(10,99),4),amounts))
        add("信息提取",f"记录(版本,金额){data}，提取版本号最大的金额",max(data)[1])
    # 来源限定为无用户正文的本地推理计量列，剔除凭据、人员、时间戳、项目及请求标识。
    usage=json.loads(query("db","""select json_agg(t) from (select distinct input_tokens a,output_tokens b,duration_ms d
       from usage_estimate where project=1 and outcome='SUCCEEDED' and provider='openai' and input_tokens>0 and output_tokens>0
       order by 1,2,3 limit 1000)t;"""))
    if len(usage)!=1000:raise ValueError("缺少有效推理计量样本")
    for i,u in enumerate(usage):
        a,b,d=u["a"],u["b"],u["d"]
        text,v=rng.choice([("输入单价2、输出8，按每百万计，折合微美元",a*2+b*8),("吞吐按输出数除总秒数，向下取整",b*1000//max(d,1)),("超出两秒服务目标的毫秒数，下限0",max(0,d-2000)),("每128个输入令牌分一块，所需块数",(a+127)//128),("总令牌数",a+b)])
        add("业务场景",f"推理记录 输入{a} 输出{b} 耗时{d}ms。{text}",v)
    for i in range(1000):add("长上下文",f"查编号{i+70000}的最新值",rng.randint(100,999))
    rows+=legacy()[9000:]
    assert len(rows)==len({str(r["prompt"]) for r in rows})==10000
    return rows

def packs(rows):
    rng=random.Random(412)
    for group in dict.fromkeys(x["group"] for x in rows[:9000]):
        ids=[i for i,r in enumerate(rows) if r["group"]==group]
        rng.shuffle(ids)
        for pos in range(0,len(ids),20):
            block=ids[pos:pos+20]
            qs=[rows[i]["prompt"] for i in block]
            msg=[dict(role="system",content="逐题独立回答。只输出20个十进制整数构成的JSON数组，按题号顺序，不解释。")]
            if group=="多轮":
                msg.extend([dict(role="user",content="请按顺序记忆以下20项\n"+"\n".join(q[0] for q in qs)),dict(role="assistant",content="已记录。")])
                qs=[q[1] for q in qs]
            if group=="长上下文":
                entries=[f"{n+70000}:{rng.randrange(100,1000)}" for n in range(1000)]
                entries+=[str(int(rows[i]["prompt"][3:8]))+":"+str(rows[i]["answer"]) for i in block]
                latest=dict(x.split(":") for x in entries)
                for i in block:
                    number=re.search(r"[0-9]+",rows[i]["prompt"])[0]
                    assert 70000<=int(number)<71000 and int(latest[number])==rows[i]["answer"]
                msg.append(dict(role="user",content="编号:值，按时间升序\n"+"\n".join(entries)))
            msg.append(dict(role="user",content="\n".join(f"{n+1}. {q}" for n,q in enumerate(qs))))
            assert sum(len(x["content"].encode()) for x in msg)<16384
            yield group,block,msg

def freeze(folder):
    rows=create()
    raw=json.dumps(rows,ensure_ascii=False,separators=(",",":"))
    folder.mkdir(mode=0o700)
    (folder/"cases.json").write_text(raw)
    digest=hashlib.sha256(raw.encode()).hexdigest()
    print(folder,digest,len(list(packs(rows))),flush=True)
    return rows,digest

def evaluate(api,mini,full):
    folder=Path(sys.argv[1])
    raw=(folder/"cases.json").read_bytes()
    digest=hashlib.sha256(raw).hexdigest()
    if digest!=sys.argv[2] or (folder/"packs").exists():raise ValueError("冻结集指纹不符或已开始")
    rows=json.loads(raw)
    groups=list(packs(rows))
    if (folder/"origin").exists():
        origin=folder.parent/(folder/"origin").read_text()
        if (origin/"cases.json").read_bytes()!=raw:raise ValueError("原始题库变化")
        execute(api,mini,full,rows,digest,lambda _: [job for job in groups if job[0]=="长上下文"],folder/"packs")
        import shutil
        for file in (origin/"packs").glob("*.json"):
            if json.loads(file.read_text())["group"]!="长上下文":shutil.copyfile(file,folder/"packs"/file.name)
    else:execute(api,mini,full,rows,digest,packs,folder/"packs")

if __name__=="__main__":
    if len(sys.argv)==1:freeze(Path(".local")/("field-"+uuid.uuid4().hex))
    else:
        import rollout
        rollout.run(live=True,quality=evaluate)
