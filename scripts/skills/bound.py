"""本地只读技能绑定。受信作业负责按当前主体、用途和任务查询授权，禁止输入方提供绑定。"""
from hashlib import sha256
from pathlib import Path
import json
import time

from .__main__ import LIMIT, TOOLS, execute, unique


def fingerprint(raw):
    return sha256(raw).hexdigest()


def versions():
    """共同运行时或规则变动后使全部旧绑定失效。"""
    base = Path(__file__).parent
    artifact = sha256()
    for file in ("__init__.py", "__main__.py", "core.py", "engineering.py", "business.py", "bound.py", "requirements.txt"):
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
    try:
        payload = json.loads(raw.decode(), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise ValueError("invalid_export") from None
    result = execute(original["code"], payload)
    if check() != binding:
        raise PermissionError()
    return result
