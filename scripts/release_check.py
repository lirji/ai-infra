"""检查本机已发布的可执行文件、挂载和 HTTP 内容。只读取选定字段，不打印环境或凭据。"""
import argparse
from dataclasses import dataclass
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zipfile import BadZipFile, ZipFile

from availability import check_sso, read_local
from edge_roll import HANDOFF, SWITCH
from site_release import ENTRY, GRAPH, JAR, ROOT, Release, digest, read_file, verify_http


RUNTIME="nexus-openai"
IMAGES={
    "java:current":("control","control-peer","edge"),
    "gateway:current":("gateway","peer","ingress","worker1","worker2"),
    "state-proxy:16":("control-router","control-router-peer"),
    "jobs:current":("quality","billing","pool-metrics"),
    "bridge:current":("event-bridge",),
    "web:current":("web",),
}
NATIVE_GO=("gateway","peer","ingress","worker1","worker2")
HASH=re.compile(r"sha256:[0-9a-f]{64}")


def run(*args):
    return subprocess.check_output(args,cwd=ROOT,text=True,timeout=25,stderr=subprocess.DEVNULL).strip()


def docker(*args):
    return run("docker","--context","desktop-linux",*args)


@dataclass(frozen=True)
class Image:
    index:str
    platform:str

    def compare(self,index,platform):
        """镜像索引可能仅因构建证明而改变，优先核对实际运行平台的清单。"""
        if not HASH.fullmatch(index) or not HASH.fullmatch(platform) or platform!=self.platform:
            return "drift"
        return "exact" if index==self.index else "same_platform"


@dataclass(frozen=True)
class Container:
    cid:str
    project:str
    service:str
    status:str
    health:str
    logging:str
    image:str
    manifest:str


def inventory():
    # 不能读取完整 inspect 配置。实际平台清单优先于编排时写入的标签。
    fields=("|".join(('{{.ID}}','{{index .Config.Labels "com.docker.compose.project"}}',
        '{{index .Config.Labels "com.docker.compose.service"}}','{{.State.Status}}',
        '{{if .State.Health}}{{.State.Health.Status}}{{end}}','{{.HostConfig.LogConfig.Type}}','{{.Image}}',
        '{{if .ImageManifestDescriptor}}{{.ImageManifestDescriptor.Digest}}{{else}}{{index .Config.Labels "com.docker.compose.image"}}{{end}}')))
    ids=[]
    for project in (RUNTIME,"nexusai","nexus-identity","nexus-metrics","nexus-vault"):
        ids.extend(docker("ps","-aq","--filter","label=com.docker.compose.project="+project).split())
    if not ids:return []
    return [Container(*line.split("|")) for line in docker("inspect","--format",fields,*ids).splitlines()]


def image_id(reference,platform):
    value=docker("image","inspect","--platform",platform,"--format","{{.Id}}",reference)
    if not HASH.fullmatch(value):raise ValueError("无平台镜像清单")
    return value


def local_image(name,platform):
    reference="nexus-local/"+name
    index=docker("image","inspect","--format","{{.Id}}",reference)
    return Image(index,image_id(reference,platform))


def file_pairs(sso):
    """以实际构建产物及仓库内的脚本为准，覆盖只读挂载和镜像内文件。"""
    build=ROOT/".local/docker-build"
    control=ROOT/".local/nexus-sso/control.jar" if sso else build/"java/control.jar"
    result={
        "control":{"/app/control.jar":control},
        "control-peer":{"/app/control.jar":control},
        "edge":{"/app/edge.jar":build/"java/edge.jar"},
        "web":{"/etc/nginx/nginx.conf":ROOT/"deploy/docker/nginx.conf"},
        "event-bridge":{"/app/"+name:ROOT/"deploy/bus"/name for name in ("bridge.py","bus_receipts.py")},
    }
    if sso:
        result["web"]["/etc/nginx/nexus/identity.stream"]=ROOT/"deploy/sso/identity.stream"
    for service in ("control-router","control-router-peer"):
        result[service]={"/etc/nexus.cfg":ROOT/"deploy/docker/control.cfg"}
    for service in NATIVE_GO:
        result[service]={"/proc/1/exe":build/"go/gateway"}
    jobs={"quality":"tests/check.py tests/quality_gate.py tests/holdout.py tests/live.py tests/trial.py tests/open_eval.py tests/rollout.py",
          "billing":"scripts/billing.py scripts/billing.sql scripts/reconcile.py scripts/invoice_preview.sql",
          "pool-metrics":"scripts/pool_metrics.py"}
    for service,paths in jobs.items():
        result[service]={"/app/"+p:ROOT/p for p in paths.split()}
    return result


def verify_files(cid,paths):
    lines=docker("exec",cid,"sha256sum",*paths).splitlines()
    actual={path:checksum for checksum,path in (line.split(maxsplit=1) for line in lines)}
    return actual=={path:digest(read_file(src)) for path,src in paths.items()}


def site(target):
    """核对候选、发布清单、站点文件和浏览器实际会读到的内容。"""
    release=Release(ROOT,target)
    _,files=release.bundle()
    published=json.loads(read_file(release.state))["current"]
    wanted={k:digest(v) for k,v in files.items() if k not in (GRAPH,JAR)}
    if target=="docker" and read_file(release.jar)!=files[JAR]:return False
    if not wanted or wanted!=published or ENTRY not in wanted:return False
    if any(digest(read_file(release.live/k))!=v for k,v in wanted.items()):return False
    verify_http(release.port,wanted)
    return len(wanted)


def native():
    run(sys.executable,"scripts/process.py","check","control","edge",*NATIVE_GO,"quality","billing","operator","console")
    local=ROOT/".local"
    for service in NATIVE_GO:
        pid=read_file(local/(service+".pid")).decode().strip()
        if not pid.isdigit():return False
        if sys.platform=="darwin":
            rows=run("lsof","-nP","-a","-p",pid,"-d","txt","-F","fin").splitlines()
            pair=["i"+str((local/"gateway").stat().st_ino),"n"+str(local/"gateway")]
            if not any(rows[i:i+2]==pair for i in range(len(rows)-1)):return False
        elif not os.path.samefile(Path("/proc")/pid/"exe",local/"gateway"):
            return False
    return True


def handoff_done(target):
    """入口返回正常响应仍可能在走临时端口。进程、标记和实际路由必须同时收敛。"""
    if target=="native":
        files=("warm-edge.pid","warm-edge.identity","warm-edge.jar","warm-edge.active",
               "standby.active","standby-control.pid","roll.lock")
        if any(os.path.lexists(ROOT/".local"/file) for file in files):return False
        port=19104
    else:
        if docker("ps","-aq","--filter","name=^/"+HANDOFF+"$"):return False
        docker("exec","nexus-openai-web-1","sh","-ec",'test ! -e "$1" && test ! -L "$1"',"edge",SWITCH)
        port=19204
    check_sso(read_local(port,"/admin/v1/sso",expected_edge="main"))
    return True


def control_package(sso):
    """身份版只在标准控制面附加 SDK 和桥接类。标准类、迁移和 Mapper 必须来自本次打包。"""
    base=ROOT/"control/target/control-1.0-SNAPSHOT.jar"
    jar=ROOT/".local/nexus-sso/control.jar" if sso else ROOT/".local/docker-build/java/control.jar"
    with ZipFile(base) as standard, ZipFile(jar) as active:
        def entries(archive):
            paths=[item.filename for item in archive.infolist() if not item.is_dir()]
            if len(paths)!=len(set(paths)):raise ValueError("运行包存在重名文件")
            return set(paths)

        expected,actual=entries(standard),entries(active)
        if not any(p.startswith("BOOT-INF/classes/") for p in expected) or not expected<=actual:
            return False
        # 逐项核对应用、启动器和依赖。只允许 build-monitor-pilot 添加指定的 SDK、协议类和桥接服务。
        extras=actual-expected
        if sso:
            root="BOOT-INF/classes/"
            service=root+"META-INF/services/ai.nexus.MonitorScope"
            bridge=root+"ai/nexus/PlatformMonitorScope.class"
            client=root+"com/lrj/authz/sdk/CentralAccessClient.class"
            if not {service,bridge,client}<=extras:return False
            if active.read(service).strip()!=b"ai.nexus.PlatformMonitorScope":return False
            sdk=re.compile(r"BOOT-INF/classes/com/lrj/authz/(?:sdk|protocol)/(?:[\w$]+/)*[\w$]+\.class")
            if any(not sdk.fullmatch(p) for p in extras-{service,bridge}):return False
        elif extras:
            return False
        return all(standard.read(p)==active.read(p) for p in expected)


def worker_versions(image,platform,replicas,pods,resolve=image_id):
    """发布中、新旧版本混用、缺少就绪副本和无效镜像标识都必须显式报错。"""
    desired,updated,available,generation,observed=replicas
    if desired<1 or desired!=updated or updated!=available or generation!=observed or len(pods)!=desired:
        return False
    for row in pods:
        phase,ready,reference=row
        if phase!="Running" or ready!="true":return False
        value=reference.rsplit("@",1)[-1].removeprefix("docker://")
        if not HASH.fullmatch(value):return False
        if value not in (image.index,image.platform) and resolve(value,platform)!=image.platform:return False
    return desired


def workers(image,platform):
    cmd=("kubectl","--context","docker-desktop","-n","nexus-runtime","get")
    config=run(*cmd,"deployment","nexus-worker","-o",
        'jsonpath={.spec.replicas} {.status.updatedReplicas} {.status.availableReplicas} {.metadata.generation} {.status.observedGeneration}')
    lines=run(*cmd,"pods","-l","app.kubernetes.io/instance=nexus-worker","-o",
        r'jsonpath={range .items[*]}{.status.phase} {.status.containerStatuses[*].ready} {.status.containerStatuses[*].imageID}{"\n"}{end}')
    return worker_versions(image,platform,list(map(int,config.split())),[v.split() for v in lines.splitlines()])


class Report:
    def __init__(self):
        self.issues=[]
        self.details={}
        self.equivalent=[]

    def check(self,name,fn):
        try:
            value=fn()
            if value:
                self.details[name]=value
                return value
        except (OSError,subprocess.SubprocessError,ValueError,KeyError,TypeError,HTTPException,BadZipFile):
            pass
        # 异常可能附带命令参数或上游返回值，只报告检查阶段和固定服务名。
        self.issues.append(name)

    def containers(self,required,items):
        apps={}
        seen=set()
        for container in items:
            key=(container.project,container.service)
            label="/".join(key)
            if key in seen:self.issues.append(label+" duplicate")
            seen.add(key)
            if container.logging!="none":self.issues.append(label+" logs")
            if container.status!="running" or container.health not in ("","healthy"):
                self.issues.append(label+" status")
            if container.project==RUNTIME:apps[container.service]=container
        for key in sorted(required-seen):
            self.issues.append("/".join(key)+" missing")
        self.details["containers"]=len(items)
        return apps

    def check_image(self,name,item,wanted):
        result=wanted.compare(item.image,item.manifest)
        if result=="drift":self.issues.append(name+" image")
        if result=="same_platform":self.equivalent.append(name)
        if item.health!="healthy":self.issues.append(name+" healthcheck")

    def verify(self,services):
        local=ROOT/".local"
        sso=(local/"nexus-sso/enabled").exists()
        required={(RUNTIME,s) for s in services}|{("nexusai","db"),("nexusai","vectors")}
        if sso:required.update(("nexus-identity",s) for s in ("db","governance","graph","casdoor"))
        if (local/"use-vault").exists():required.add(("nexus-vault","vault"))
        if (local/"openai-profile").exists():required.update(("nexus-metrics",s) for s in ("grafana","prometheus","jaeger"))
        items=self.check("inventory",inventory)
        if not items:return
        self.details.pop("inventory")
        apps=self.containers(required,items)
        platform=self.check("platform",lambda:docker("version","-f","{{.Server.Os}}/{{.Server.Arch}}"))
        if not platform:return
        pairs=file_pairs(sso)
        for image,names in IMAGES.items():
            active=sorted(services.intersection(names))
            if not active:continue
            wanted=self.check("image "+image,lambda:local_image(image,platform))
            if not wanted:continue
            self.details["image "+image]=wanted.platform[:19]
            for name in active:
                if name in apps:
                    self.check_image(name,apps[name],wanted)
                    self.check(name+" files",lambda:verify_files(apps[name].cid,pairs[name]))
                    if name in ("control-router","control-router-peer"):
                        port=19136 if name=="control-router" else 19137
                        self.check(name+" backends",lambda:docker("exec",apps[name].cid,"wget","-T","3","-qO-",
                                           f"http://127.0.0.1:{port}/ready/console")=="2")
            if image=="gateway:current" and (local/"cluster-workers").exists():
                self.check("workers",lambda:workers(wanted,platform))
        self.check("native processes",native)
        for name in ("native","docker"):
            self.check(name+" handoff",lambda:handoff_done(name))
        self.check("control build",lambda:control_package(sso))
        control=local/"nexus-sso/control.jar" if sso else ROOT/"control/target/control-1.0-SNAPSHOT.jar"
        self.check("native control",lambda:read_file(local/"control.jar")==read_file(control))
        for target,path in (("native",local/"edge.jar"),("docker",local/"docker-build/java/edge.jar")):
            self.check(target+" edge",lambda:read_file(path)==read_file(ROOT/"edge/target/edge-1.0-SNAPSHOT.jar"))
        self.check("native site",lambda:site("native"))
        if sso:
            self.check("docker site",lambda:site("docker"))
            for item in items:
                if item.project=="nexus-identity" and item.service=="governance":
                    self.check("governance jar",lambda:verify_files(item.cid,{"/app/server.jar":local/"nexus-sso/server.jar"}))

    def result(self):
        return dict(ok=not self.issues,checks=self.details,same_platform=self.equivalent,issues=self.issues)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json",action="store_true")
    args=parser.parse_args()
    report=Report()
    services=set(sys.stdin.read().split())
    if not {"control","control-peer","gateway","peer","ingress","edge","web"}<=services:
        report.issues.append("compose services")
    else:
        report.verify(services)
    print(json.dumps(report.result(),ensure_ascii=False,indent=None if args.json else 2))
    sys.exit(1 if report.issues else 0)
