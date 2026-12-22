"""原生与 Docker 共用静态站点发布流程。候选包在站点之外，入口最后原子替换。"""
import argparse
from contextlib import contextmanager
import fcntl
from hashlib import sha256
from http.client import HTTPConnection
from io import BytesIO
import json
import os
from pathlib import Path
import re
import tempfile
from zipfile import ZipFile


ROOT=Path(__file__).resolve().parents[1]
ENTRY="index.html"
GRAPH=".vite/manifest.json"
JAR="control.jar"
ASSET=re.compile(r"assets/[\w.-]+-[A-Za-z0-9_-]{8,}\.(?:js|css)",re.ASCII)


def digest(content):
    return sha256(content).hexdigest()


def read_file(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("发布文件缺失或为链接 "+path.name)
    return path.read_bytes()


def replace(path,content,mode=0o644):
    """在同一目录完成写入和换名，已有挂载点保持不变。"""
    if path.is_symlink():
        raise ValueError("拒绝写入链接 "+path.name)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
        source=Path(tmp.name)
        try:
            tmp.write(content)
            tmp.flush()
            os.fchmod(tmp.fileno(),mode)
            os.fsync(tmp.fileno())
            source.replace(path)
        finally:
            source.unlink(missing_ok=True)


def validate(files):
    """按 Vite 构建清单检查入口、动态模块及样式，禁止目录穿越和缺失依赖。"""
    graph=json.loads(files[GRAPH])
    required=set()
    for chunk in graph.values():
        required.add(chunk["file"])
        for key in ("css","assets"):
            required.update(chunk.get(key,[]))
        for key in ("imports","dynamicImports"):
            if not set(chunk.get(key,[]))<=graph.keys():
                raise ValueError("构建清单缺少依赖")
    assets=set(files)-{GRAPH,ENTRY,JAR}
    if required!=assets or any(not ASSET.fullmatch(path) for path in assets):
        raise ValueError("静态资源与构建清单不一致")
    links=entry_links(files[ENTRY])
    if not links<=assets or graph[ENTRY]["file"] not in links or not all(files.values()):
        raise ValueError("入口未引用完整构建")


def entry_links(data):
    links=set(re.findall(r'(?:src|href)="/(assets/[^"]+)"',data.decode()))
    if not links or not all(ASSET.fullmatch(item) for item in links):
        raise ValueError("站点入口无效")
    return links


def verify_http(port,expected):
    """仅从本机对应端口读取，不使用代理，不跟随重定向。逐个核对懒加载模块。"""
    client=HTTPConnection("127.0.0.1",port,timeout=5)
    try:
        for name,checksum in expected.items():
            if name!=ENTRY and not ASSET.fullmatch(name):
                raise ValueError("站点清单存在未知路径")
            client.request("GET","/" if name==ENTRY else "/"+name,headers={"Accept-Encoding":"identity"})
            response=client.getresponse()
            if response.status!=200 or digest(response.read(16*1024*1024))!=checksum:
                raise ValueError(f"{port} 未提供预期文件 {name}")
    finally:
        client.close()


class Release:
    def __init__(self,root,kind):
        self.docker=kind=="docker"
        self.port=19204 if self.docker else 19104
        self.jar=root/".local/nexus-sso"/JAR
        self.live=self.jar.parent/"site" if self.docker else root/"nexus-console/dist"
        self.directory=root/".local/web-release"/kind
        self.candidate=self.directory/"candidate.zip"
        self.state=self.directory/"published.json"

    @contextmanager
    def locked(self):
        self.directory.mkdir(parents=True,exist_ok=True)
        with (self.directory/".lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            yield

    def stage(self,source,control=None):
        """构建成功只替换一个候选包。运行中的身份包、入口及挂载目录不受影响。"""
        if self.docker!=bool(control):
            raise ValueError("身份包与站点类型不符")
        if source.is_symlink() or any(path.is_symlink() for path in source.rglob("*")):
            raise ValueError("构建目录不允许链接")
        files={p.relative_to(source).as_posix():read_file(p) for p in source.rglob("*") if p.is_file()}
        if JAR in files:
            raise ValueError("身份包不可放在网站内")
        if control:
            files[JAR]=read_file(control)
        validate(files)
        data=BytesIO()
        with ZipFile(data,"w") as archive:
            for name,content in sorted(files.items()):
                archive.writestr(name,content)
        replace(self.candidate,data.getvalue(),0o600)

    def bundle(self):
        if not self.candidate.exists():
            # 兼容首次升级前仅有已发布站点的环境，允许仅更新身份配置。
            index=read_file(self.live/ENTRY)
            for name in entry_links(index):
                read_file(self.live/name)
            return digest(index),{}
        data=read_file(self.candidate)
        with ZipFile(BytesIO(data)) as archive:
            files={name:archive.read(name) for name in archive.namelist()}
        if self.docker!=(JAR in files):
            raise ValueError("站点候选包类型不符")
        validate(files)
        return digest(data),files

    def check_names(self,files):
        """预览服务器区分路径大小写。文件系统即使能读出相同字节也不能认为两条 URL 等价。"""
        assets=self.live/"assets"
        if self.live.is_symlink() or assets.is_symlink():
            raise ValueError("发布目录异常")
        names={}
        if assets.exists():
            for path in assets.iterdir():
                names.setdefault(path.name.casefold(),set()).add(path.name)
        for item in files:
            if not item.startswith("assets/"):continue
            name=Path(item).name
            variants=names.setdefault(name.casefold(),set())
            if variants-{name}:
                raise ValueError("静态资源大小写冲突 "+item)
            variants.add(name)

    def install(self):
        """显式换包时才更新下次启动使用的 JAR。返回本次候选标识，滚动期间更换候选则终止切页。"""
        token,files=self.bundle()
        self.check_names(files)
        if self.docker:
            if files and (not self.jar.exists() or read_file(self.jar)!=files[JAR]):
                replace(self.jar,files[JAR],0o444)
            if not read_file(self.jar):
                raise ValueError("身份包为空")
        return token

    def prepare(self):
        """初装时提供启动健康检查所需的入口，已有站点由显式发布切换。"""
        if self.docker and not self.jar.exists():
            self.install()
        if not (self.live/ENTRY).exists():
            self.publish()

    def publish(self,expected=None,verify=False):
        token,files=self.bundle()
        if expected and expected!=token:
            raise ValueError("滚动过程中候选已变化，保留当前入口")
        if not files:
            return
        self.check_names(files)
        if self.docker and read_file(self.jar)!=files.pop(JAR):
            raise ValueError("候选与当前身份包不一致，保留当前入口")
        files.pop(GRAPH)
        current={path:digest(data) for path,data in files.items()}
        prior=json.loads(read_file(self.state)) if self.state.exists() else {}
        old=prior.get("current",{})
        previous=prior.get("previous",{}) if old==current else old
        owned=prior.get("owned",{})
        if (self.live.is_symlink() or (self.live/"assets").is_symlink() or
                any(not ASSET.fullmatch(path) for path in owned)):
            raise ValueError("发布目录或历史清单异常")
        for path in (self.live,self.live/"assets"):
            if not path.exists():
                path.mkdir(parents=True)
                if self.docker:path.chmod(0o755)
        entry=self.live/ENTRY
        original=read_file(entry) if entry.exists() else None
        # 已缓存的带散列文件不可原地改写。先检查全部冲突，再安装新文件。
        for name,content in files.items():
            target=self.live/name
            if name!=ENTRY and target.exists() and read_file(target)!=content:
                raise ValueError("已存在同名不同内容的静态资源 "+name)
        installed=[]
        try:
            for name,content in files.items():
                target=self.live/name
                if name!=ENTRY and not target.exists():
                    replace(target,content)
                    installed.append(target)
                    owned[name]=current[name]
            # 在真实服务上先验证全部资源，避免首批打开新版页面的用户遇到 404。
            if verify:
                verify_http(self.port,{k:v for k,v in current.items() if k!=ENTRY})
            if original!=files[ENTRY]:
                replace(entry,files[ENTRY])
            if verify:
                verify_http(self.port,{ENTRY:current[ENTRY]})
            keep=set(current)|set(previous)
            state=dict(current=current,previous=previous,owned={k:v for k,v in owned.items() if k in keep})
            replace(self.state,json.dumps(state,sort_keys=True).encode(),0o600)
        except BaseException:
            if original is None:
                entry.unlink(missing_ok=True)
            elif not entry.is_file() or read_file(entry)!=original:
                replace(entry,original)
            for target in installed:
                if target.is_file() and not target.is_symlink() and read_file(target)==files["assets/"+target.name]:
                    target.unlink()
            raise
        # 只回收本流程创建且内容未变的文件，旧目录中的未知资源保持原状。
        retained={name.casefold() for name in keep}
        for name in owned.keys()-keep:
            if name.casefold() in retained:continue
            path=self.live/name
            if path.is_file() and not path.is_symlink() and digest(read_file(path))==owned[name]:
                path.unlink()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("stage","prepare","install","publish"))
    parser.add_argument("target",choices=("native","docker"))
    parser.add_argument("--site",type=Path)
    parser.add_argument("--control",type=Path)
    parser.add_argument("--expected")
    parser.add_argument("--verify",action="store_true")
    args=parser.parse_args()
    release=Release(ROOT,args.target)
    with release.locked():
        if args.action=="stage":
            if not args.site:parser.error("请提供 --site")
            release.stage(args.site,args.control)
        elif args.action=="install":
            print(release.install())
        elif args.action=="prepare":
            release.prepare()
        else:
            release.publish(args.expected,args.verify)


if __name__=="__main__":
    main()
