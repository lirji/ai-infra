"""本地只读技能绑定。受信作业负责按当前主体、用途和任务查询授权，禁止输入方提供绑定。"""
from hashlib import sha256
from pathlib import Path
import json
import time
import os
import subprocess
import signal
import sys
import tempfile
from .worker import OUTPUT_LIMIT

from .__main__ import LIMIT, TOOLS, unique


def fingerprint(raw):
    return sha256(raw).hexdigest()


def versions():
    """共同运行时或规则变动后使全部旧绑定失效。"""
    base = Path(__file__).parent
    artifact = sha256()
    for file in ("__init__.py", "__main__.py", "core.py", "engineering.py", "business.py", "bound.py", "worker.py", "../retrieval_evidence.py", "requirements.txt"):
        artifact.update(fingerprint((base / file).read_bytes()).encode())
    return {code: dict(code=code, revision=1, effect="READ", artifact=artifact.hexdigest(),
                       schema=fingerprint(json.dumps(model.model_json_schema(), sort_keys=True).encode()))
            for code, model in TOOLS.items()}


def invoke(task, load, current, clock=time.time):
    """读取前、执行前和输出前重新核对。绑定同时固定导出摘要，失权后丢弃整个结果。"""
    keys = {"project", "app", "subject", "taskRef", "purpose", "scope", "code", "inputDigest"}
    if set(task) != keys or not all(type(v) is str and v.strip() for k, v in task.items() if k != "project"):
        raise PermissionError()
    if type(task["project"]) is not int or task["project"] < 1:
        raise PermissionError()
    version = versions().get(task["code"])
    if not version:
        raise PermissionError()
    expected = {**task, **version, "state": "APPROVED", "enabled": True}
    original = dict(task)

    def check():
        grant = current()
        if not grant or original != task or grant.get("enabled") is not True:
            raise PermissionError()
        if any(type(grant.get(k)) is not type(v) or grant[k] != v for k, v in expected.items()):
            raise PermissionError()
        if type(grant.get("expires")) is not int or grant["expires"] <= clock():
            raise PermissionError()
        return dict(grant)

    binding = check()
    raw = load(LIMIT + 1)
    if type(raw) is not bytes or len(raw) > LIMIT or fingerprint(raw) != original["inputDigest"]:
        raise ValueError("invalid_export")
    if check() != binding:
        raise PermissionError()
    result = isolated(original["code"], version["artifact"], raw)
    if check() != binding:
        raise PermissionError()
    return result


def isolated(code,artifact,raw):
    """独立进程只传固定技能编号、登记摘要和标准输入，不继承服务环境与文件描述符。"""
    worker=Path(__file__).resolve().with_name("worker.py")
    with tempfile.TemporaryDirectory() as root, tempfile.TemporaryFile(dir=root) as output:
        with subprocess.Popen([sys.executable,"-I","-B",str(worker),code,artifact],
                cwd=root,env={"LANG":"C.UTF-8"},stdin=subprocess.PIPE,stdout=output,
                stderr=subprocess.DEVNULL,start_new_session=True) as child:
            try:
                child.communicate(raw,timeout=10)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(child.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()
                raise TimeoutError("skill_timeout") from None
            output.seek(0)
            data=output.read(OUTPUT_LIMIT+1)
            if child.returncode not in (0,1,2) or not data or len(data)>OUTPUT_LIMIT:
                raise RuntimeError("skill_runner_failed")
            result=json.loads(data.decode(),object_pairs_hook=unique)
            if type(result) is not dict or result.get("status")!=("pass","review","invalid")[child.returncode]:
                raise RuntimeError("skill_protocol_failed")
            return result
