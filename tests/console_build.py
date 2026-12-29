"""检查与日常工作台共享源码，构建和浏览器回归只使用本次临时站点。"""
import hashlib
import gzip
import re
import os
from pathlib import Path
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parents[1]
WEB=ROOT/"nexus-console"


def published():
    """检查当前入口及全部懒加载资源。干净检出没有运行目录时返回空快照。"""
    live=WEB/"dist"
    return {f.relative_to(live):hashlib.sha256(f.read_bytes()).digest()
            for f in live.rglob("*") if f.is_file()}


def verify():
    original=published()
    try:
        with tempfile.TemporaryDirectory(prefix="nexus-check-") as directory:
            site=Path(directory).resolve()/"site"
            env=dict(os.environ,NEXUS_TEST_SITE=str(site))
            env.pop("VITE_NEXUS_DOCKER",None)
            subprocess.run(["scripts/web-build","--outDir",str(site),"--emptyOutDir"],
                           cwd=ROOT,env=env,check=True)
            if not (site/"index.html").is_file():
                raise RuntimeError("未生成独立站点")
            entry=re.findall(r'/(assets/[^"]+\.js)"',(site/"index.html").read_text())
            assert entry and all("Operations-" not in name for name in entry)
            size=sum(len(gzip.compress((site/name).read_bytes(),6)) for name in set(entry))
            home,=site.glob("assets/HomeHealth-*.js")
            health=len(gzip.compress(home.read_bytes(),6))
            assert size<=265000 and health<=4500,(size,health)
            print("gzip entry bytes",size,"home widget",health,flush=True)
            for script in ("local-session-cleanup-test.mjs","edge-test.mjs","business-test.mjs","task-value-test.mjs","account-test.mjs","tab-poll-test.mjs"):
                subprocess.run(["node",script],cwd=WEB,env=env,check=True,timeout=150)
    finally:
        if original!=published():
            raise RuntimeError("检查期间已发布站点发生变化")
    print("PASS browser checks ran from a temporary build, published site unchanged")


if __name__=="__main__":
    verify()
