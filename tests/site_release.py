"""仅操作临时构建与回环 HTTP。覆盖候选完整性、滚动竞争、入口恢复和兼容保留。"""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import contextlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import site_release as publish
from site_release import ENTRY, GRAPH, Release, digest, verify_http


class SiteTest(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.release=Release(self.root,"docker")
        self.release.jar.parent.mkdir(parents=True)
        self.package=self.root/"control.jar"
        self.package.write_bytes(b"new backend")
        # Python 3.10 也要在异常退出时按获取的逆序释放锁和模拟对象。
        stack=contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(self.release.locked())

    def build(self,tag):
        site=self.root/tag
        (site/GRAPH).parent.mkdir(parents=True)
        (site/"assets").mkdir()
        entry=f"assets/index-{tag*8}.js"
        lazy=f"assets/later-{tag*8}.js"
        style="assets/layout-shared01.css"
        (site/entry).write_text("entry "+tag)
        (site/lazy).write_text("later "+tag)
        (site/style).write_text("shared")
        (site/ENTRY).write_text(f'<script type="module" src="/{entry}"></script>')
        (site/GRAPH).write_text(json.dumps({ENTRY:dict(file=entry,dynamicImports=["lazy"],css=[style]),
                                            "lazy":dict(file=lazy)}))
        return site

    def stage(self,tag):
        site=self.build(tag)
        self.release.stage(site,self.package)
        return site

    def test_bootstrap_and_configuration_only(self):
        r=self.release
        site=self.stage("a")
        self.assertFalse(r.live.exists())
        self.assertFalse(r.jar.exists())
        r.prepare()
        self.assertEqual(r.jar.read_bytes(),b"new backend")
        self.assertEqual((r.live/ENTRY).read_bytes(),(site/ENTRY).read_bytes())
        r.candidate.unlink()
        r.publish(r.install())
        self.assertFalse((r.live/GRAPH).exists())
        self.assertFalse((r.live/"control.jar").exists())

    def test_case_alias_stops_before_jar_or_entry_change(self):
        r=self.release
        old=self.stage("a")
        r.prepare()
        self.package.write_bytes(b"other backend")
        new=self.build("b")
        before="assets/layout-shared01.css"
        after="assets/Layout-shared01.css"
        (new/before).rename(new/after)
        manifest=new/GRAPH
        manifest.write_text(manifest.read_text().replace(before,after))
        r.stage(new,self.package)
        for operation in (r.install,r.publish):
            with self.assertRaisesRegex(ValueError,"大小写冲突"):operation()
        self.assertEqual(r.jar.read_bytes(),b"new backend")
        self.assertEqual((r.live/ENTRY).read_bytes(),(old/ENTRY).read_bytes())
        self.assertRaises(ValueError,r.check_names,{"assets/X-12345678.js":1,"assets/x-12345678.js":1})

    def test_failed_build_and_mixed_candidates(self):
        r=self.release
        site=self.stage("a")
        token=r.install()
        r.publish(token)
        self.package.write_bytes(b"changed")
        other=self.build("b")
        lazy=other/"assets/later-bbbbbbbb.js"
        lazy.unlink()
        self.assertRaises(ValueError,r.stage,other,self.package)
        lazy.symlink_to(site/ENTRY)
        self.assertRaises(ValueError,r.stage,other,self.package)
        self.assertEqual(digest(r.candidate.read_bytes()),token)
        self.stage("c")
        self.assertEqual(r.jar.read_bytes(),b"new backend")
        self.assertRaises(ValueError,r.publish)
        updated=r.install()
        self.assertRaises(ValueError,r.publish,token)
        self.assertEqual((r.live/ENTRY).read_bytes(),(site/ENTRY).read_bytes())
        collision=r.live/"assets/index-cccccccc.js"
        collision.write_text("unmanaged")
        self.assertRaises(ValueError,r.publish,updated)
        self.assertEqual(collision.read_text(),"unmanaged")
        self.assertEqual((r.live/ENTRY).read_bytes(),(site/ENTRY).read_bytes())

    def test_entry_last_and_http_rollback(self):
        r=self.release
        old=self.stage("a")
        r.prepare()
        first=r.state.read_bytes()
        new=self.stage("b")
        token=r.install()
        r.prepare()
        self.assertEqual((r.live/ENTRY).read_bytes(),(old/ENTRY).read_bytes())
        original=publish.replace
        def guarded(path,data,mode=0o644):
            if path==r.live/ENTRY and data==(new/ENTRY).read_bytes():
                self.assertEqual((r.live/"assets/later-bbbbbbbb.js").read_text(),"later b")
            original(path,data,mode)
        class Handler(SimpleHTTPRequestHandler):
            broken=True
            def __init__(self,*args,**kwargs):
                super().__init__(*args,directory=str(r.live),**kwargs)
            def log_message(self,*args):pass
            def do_GET(self):
                if self.broken and "later-bbbbbbbb" in self.path:
                    return self.send_error(404)
                super().do_GET()
        with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server,patch.object(publish,"replace",guarded):
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            r.port=server.server_port
            try:
                self.assertRaises(ValueError,r.publish,token,True)
                self.assertEqual((r.live/ENTRY).read_bytes(),(old/ENTRY).read_bytes())
                self.assertEqual(r.state.read_bytes(),first)
                verify_http(r.port,json.loads(first)["current"])
                self.assertFalse((r.live/"assets/later-bbbbbbbb.js").exists())
                Handler.broken=False
                # 所有资源在换页前都可读，但代理在切页后还可能返回旧入口。
                def stale(port,files):
                    if ENTRY in files:
                        self.assertEqual((r.live/ENTRY).read_bytes(),(new/ENTRY).read_bytes())
                        raise ValueError("代理未切换")
                    verify_http(port,files)
                with patch.object(publish,"verify_http",stale):
                    self.assertRaises(ValueError,r.publish,token,True)
                verify_http(r.port,json.loads(first)["current"])
                r.publish(token,True)
                verify_http(r.port,json.loads(r.state.read_bytes())["current"])
                self.assertEqual((r.live/ENTRY).read_bytes(),(new/ENTRY).read_bytes())
            finally:
                server.shutdown()
                thread.join()

    def test_only_collect_owned_older_assets(self):
        r=Release(self.root,"native")
        with r.locked():
            (r.live/"assets").mkdir(parents=True)
            unmanaged=r.live/"assets/existing-12345678.js"
            unmanaged.write_text("legacy")
            for tag in ("a","b","c"):
                r.stage(self.build(tag))
                r.publish()
                r.publish()
                if tag=="a":
                    (r.live/"assets/later-aaaaaaaa.js").write_text("custom")
                if tag=="b":
                    self.assertTrue((r.live/"assets/index-aaaaaaaa.js").exists())
                    self.assertRaises(ValueError,verify_http,0,{"../outside":"bad"})
            self.assertEqual(unmanaged.read_text(),"legacy")
            self.assertEqual((r.live/"assets/later-aaaaaaaa.js").read_text(),"custom")
            self.assertFalse((r.live/"assets/index-aaaaaaaa.js").exists())
            self.assertTrue((r.live/"assets/later-bbbbbbbb.js").exists())
            self.assertTrue((r.live/"assets/layout-shared01.css").exists())


if __name__=="__main__":
    unittest.main()
