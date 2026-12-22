"""核对本机双库，仅追加主库生成的隔离评测，不复制凭据、正式证明或账务。"""
import fcntl
import json
from pathlib import Path
import subprocess
import time
import uuid
from doctor import replicas

ROOT=Path(__file__).resolve().parents[1]/".local"


def query(container,sql):
    args=["docker","--context","desktop-linux","exec","-i",container,"psql","-XqAt",
          "-v","ON_ERROR_STOP=1","-U","nexus","-d","nexus"]
    return subprocess.check_output(args,input=sql,text=True,timeout=20,stderr=subprocess.DEVNULL).strip()


def append(run):
    run=str(uuid.UUID(run))
    # 保留原时间戳和结论，备库已有相同编号但内容不同则报警，绝不更新。正式门禁运行期间禁止自动补写。
    payload=query("nexusai-db-1",f"""
        select encode(convert_to(row_to_json(b)::text,'UTF8'),'hex') from business_review b
        where project=1 and run='{run}' and mode='SANDBOX' and deployment is null""")
    if not payload or len(payload)>500000 or bytes.fromhex(payload).hex()!=payload:
        raise ValueError("主库评测缺失")
    return query("nexus-openai-db-1",f"""begin;
        set local lock_timeout='2s';
        lock table business_review in share row exclusive mode;
        create temp table candidate on commit drop as
        select * from jsonb_populate_record(null::business_review,convert_from(decode('{payload}','hex'),'UTF8')::jsonb);
        insert into business_review select c.* from candidate c
        join project p on p.id=c.project join route_revision r on r.project=p.id and r.revision=p.revision
        where c.project=1 and c.baseline=coalesce(r.baseline,r.revision) and c.mode='SANDBOX'
        and not exists(select from business_review where project=1 and mode='LIVE')
        on conflict(run) do nothing;
        select exists(select from candidate c join business_review b on b.run=c.run
                      where to_jsonb(c)=to_jsonb(b));
        commit;""")=="t"


def check(run):
    state=dict(at=int(time.time()),status="unavailable")
    try:
        with (ROOT/"budget/switch.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            if (ROOT/"budget/owner").read_text().strip()!="native":
                raise RuntimeError("预算环境已改变")
            state.update(replicas(deep=True))
            if state["status"]=="ok" and run:
                if not append(run):
                    state["status"]="review_conflict"
                else:
                    state["run"]=run
    except (ValueError,RuntimeError,OSError,subprocess.SubprocessError,KeyError):
        state["status"]="unavailable"
    path=ROOT/"business-replica.json"
    temp=path.with_suffix(".next")
    temp.write_text(json.dumps(state))
    temp.replace(path)
    if state["status"]!="ok":
        raise RuntimeError("双库核验异常，保留现场，请查 business-replica.json")
