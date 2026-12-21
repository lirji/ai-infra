"""检验固定版本 SDK 的实际打包产物，仅使用临时目录和回环端口。"""
from pathlib import Path
import os
import subprocess
import tempfile

root=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as directory:
    jar=Path(directory)/"control.jar"
    env=dict(PATH=os.environ["PATH"],HOME=os.environ["HOME"],
             AUTH_PLATFORM_SOURCE=os.getenv("AUTH_PLATFORM_SOURCE",str(root.parent/"LLM/auth-platform")))
    subprocess.run([root/"scripts/build-monitor-pilot",jar],check=True,env=env)
    subprocess.run(["jar","xf",jar,"BOOT-INF"],cwd=directory,check=True)
    cp="BOOT-INF/classes:BOOT-INF/lib/*:."
    subprocess.run(["javac","-proc:none","-cp",cp,"-d",".",root/"tests/ScopeDiagnosticsTest.java"],cwd=directory,check=True)
    subprocess.run(["java","-ea","-cp",cp,"ai.nexus.ScopeDiagnosticsTest"],cwd=directory,env=env,check=True,timeout=20)
