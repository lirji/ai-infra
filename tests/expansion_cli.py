"""统一命令必须按独立登记固定用途、输入及项目。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys
sys.path.insert(0,"scripts")
from expansion_review import canonical,digest,review

with TemporaryDirectory() as tmp:
    root=Path(tmp)
    source,auth=root/"input.json",root/"grant.json"
    m=dict(schema="expansion-review/1",project=1,purpose="dev",kind="generate-dev",
           data=dict(rules=[dict(policy="returns",revision="v2",family="returns",days=14,approved=True)]))
    g=dict(schema="review-grant/1",project=1,purpose="dev",kind=m["kind"],enabled=True,
           inputDigest=digest(m),expires=4102444800)
    source.write_text(canonical(m))
    auth.write_text(canonical(g))
    def run(code):
        proc=subprocess.run(["scripts/nexus","review-export",str(source),"--grant",str(auth),"--pin",digest(g),"--project","1"],
                            capture_output=True,timeout=10)
        assert proc.returncode==code,(proc.returncode,proc.stderr)
        return json.loads(proc.stdout)
    result=run(0)
    assert not result["releaseAllowed"] and len(result["result"])==8
    try:review(source,auth,digest(g),1,iter([1,2,g["expires"]]).__next__)
    except ValueError:pass
    else:raise AssertionError("复核期间授权过期")
    source.write_text(canonical(dict(m,project=2)))
    assert run(2)["decision"]=="HOLD"
    source.write_text(canonical(m))
    auth.write_text(canonical(dict(g,enabled=False)))
    assert run(2)["decision"]=="HOLD"
print("PASS offline review CLI, digest and authorization change")
