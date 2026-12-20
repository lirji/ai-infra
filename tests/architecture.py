"""固定跨层约束，在已有编译、竞态和浏览器门禁外检查职责回退。"""
from pathlib import Path
import re
import xml.etree.ElementTree as ET


def verify():
    java=Path("control/src/main/java/ai/nexus")
    for source in java.glob("*.java"):
        content=source.read_text()
        if "@RestController" in content or "@Service" in content:
            assert not re.search(r"private\s+final\s+\w*Api\s+\w+",content),source
        if source.name.endswith("Service.java"):
            assert not re.search(r"\b\w*Api\.",content),source
    # 计费接口禁止退回无类型输入。唯一键幂等条件另有隔离数据库冲突用例。
    assert "@RequestBody UsageReceipt" in (java/"Api.java").read_text()
    mapper=Path("control/src/main/resources/mapper")
    for file in mapper.glob("*.xml"):
        root=ET.parse(file).getroot()
        names=[item.attrib["id"] for item in root if "id" in item.attrib]
        assert len(names)==len(set(names)),file
    for file in ("main.go","pipeline.go"):
        code=(Path("gateway")/file).read_text()
        for part in re.split(r"(?m)^func ",code)[1:]:
            name=part.split("{",1)[0]
            if file=="pipeline.go" or name.startswith("inferWithID"):
                assert len(part.splitlines())<=120,name
    web=Path("nexus-console")
    for file,limit in (("Workspace",720),("Tenancy",620),("Platform",480)):
        body=(web/(file+".tsx")).read_text()
        assert len(body.splitlines())<=limit,file
    for file in ("Workspace","UsageTable","TenantPermissions"):
        assert not re.search(r"\bany\b",(web/(file+".tsx")).read_text()),file
    print("PASS controller boundaries, typed receipts, mapper IDs, pipeline and workspace limits")


if __name__=="__main__":
    verify()
