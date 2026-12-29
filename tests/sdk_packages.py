"""独立构建并在空消费目录安装 SDK，复用三端同一套回环契约。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import os
import subprocess
import sys

with TemporaryDirectory() as tmp:
    root = Path(tmp).resolve()
    packages = root/"packages"
    subprocess.run(["scripts/build-sdk",str(packages)],check=True,timeout=180)
    hashes = (packages/"SHA256SUMS").read_text().splitlines()
    assert len(hashes)==4
    for line in hashes:
        expected,name=line.split("  ")
        assert hashlib.sha256((packages/name).read_bytes()).hexdigest()==expected
    subprocess.run([sys.executable,"-m","venv",str(root/"env")],check=True)
    python = root/"env/bin/python"
    subprocess.run([python,"-m","pip","install","--no-index","--no-deps",next(packages.glob("*.whl"))],check=True)
    subprocess.run([python,"-I","-B","tests/sdk_contract.py"],check=True,timeout=100,
                   env=dict(os.environ,NEXUS_TEST_SDK_ARTIFACTS=str(packages)))
