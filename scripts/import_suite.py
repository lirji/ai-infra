"""只允许导入完整、互斥且可与研发账本逐组核对的真实题组。"""
import json,sys,subprocess,uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tests"))
from corpus import freeze
from benchmark_v2 import VERSION
folder=Path(sys.argv[1])
if not __debug__:raise RuntimeError("导入时禁止关闭校验")
run=uuid.UUID(folder.name.removeprefix("suite-"))
raw,digest=freeze()
assert digest==VERSION
data=json.loads(raw)
reports=[json.loads(p.read_text()) for p in sorted(folder.glob("*.json"))]
assert len(reports)==len({r["rid"] for r in reports})==240
for model in ("gpt-4.1","gpt-4.1-mini"):
    assert sorted(i for r in reports if r["model"]==model for i in r["ids"])==list(range(1200))
for row in reports:
    uuid.UUID(row["rid"])
    assert all(type(v) is bool for v in row["scores"])
    assert row["version"]==VERSION and len(row["scores"])==len(row["ids"])==10
    assert all(data[i]["group"]==row["group"] for i in row["ids"])
pairs=json.loads(Path(".local/vector-suite.json").read_text())
assert [r["id"] for r in pairs]==list(range(1200,1700))
assert all(r["correct"] is (r["accepted"]==(data[r["id"]]["answer"]=="1")) for r in pairs)
payload=json.dumps(dict(id=str(run),digest=digest,dataset=data,reports=reports,pairs=pairs),ensure_ascii=False)
sql=Path("scripts/import_suite.sql").read_text().replace("-- payload",payload.replace(chr(92),chr(92)*2))
subprocess.run(["docker","compose","exec","-T","db","psql","-X","-v","ON_ERROR_STOP=1","-U","nexus","-d","nexus"],input=sql.encode(),check=True)
