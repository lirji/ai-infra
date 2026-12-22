"""固定跨层约束，在已有编译、竞态和浏览器门禁外检查职责回退。"""
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET


def verify_compiled_boundaries(java):
    """检查字节码中的类型依赖，覆盖注解服务、持久层、嵌套 DTO 及非 Service 命名的实现。"""
    controllers=set()
    domain=set()
    for source in java.rglob("*.java"):
        name="ai.nexus."+str(source.relative_to(java).with_suffix("")).replace("/",".")
        content=source.read_text()
        if "@RestController" in content:
            controllers.add(name)
        if any(mark in content for mark in ("@Mapper","@Service","@Component")) or name.endswith(("Mapper","Service","Store")):
            domain.add(name)
    deps=subprocess.check_output(["jdeps","--ignore-missing-deps","-verbose:class","-filter:none",
                                  "control/target/classes"],text=True)
    checked=set()
    errors=[]
    for line in deps.splitlines():
        parts=line.split()
        if len(parts)<3 or parts[1]!="->":continue
        owner,target=(item.split("$")[0] for item in (parts[0],parts[2]))
        checked.add(owner)
        # 组装层不能在事务外重新取数，身份层不能反向调用报表或治理入口。
        if owner=="ai.nexus.ReportFields" and (target.startswith("ai.nexus.") and target.endswith("Mapper") or target in
                {"ai.nexus.Store","ai.nexus.ConsoleSessions","ai.nexus.AuthorizationService"}):
            errors.append((owner,parts[2]))
        if owner in {"ai.nexus.ConsoleSessions","ai.nexus.SessionStore","ai.nexus.AuthorizationService"} and target in {
                "ai.nexus.ReportingService","ai.nexus.ReportFacade","ai.nexus.OpsMapper","ai.nexus.GovernanceApi"}:
            errors.append((owner,parts[2]))
        if owner in domain and target in controllers:
            errors.append((owner,parts[2]))
    assert domain<=checked,domain-checked
    assert not errors,errors
    for mapper in Path("control/src/main/resources/mapper").glob("*.xml"):
        assert not any(name+"$" in mapper.read_text() for name in controllers),mapper


def verify():
    java=Path("control/src/main/java/ai/nexus")
    verify_compiled_boundaries(java)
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
