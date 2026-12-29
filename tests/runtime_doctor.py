"""离线验证双工作区诊断与长测身份选择。仅在回环启动临时 HTTP 服务。"""
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch
import base64
import io
import json
import os
import sys
import tempfile
import shutil
import subprocess
import time
import threading
import unittest
import urllib.error

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import availability as av
import doctor
import service_logs

SSO=dict(enabled=True,primary="casdoor",issuer="http://127.0.0.1:18190",client="nexus-console")


class PulseTest(unittest.TestCase):
    def test_identity(self):
        with patch.dict(os.environ,{"ADMIN_PASSWORD":"a","TEAM_PASSWORD":"b"},clear=True), \
             patch.object(Path,"is_file") as marker, patch.object(av,"read_local") as read:
            for active,identity in [(True,b"admin:a"),(False,b"team:b")]:
                marker.return_value=active
                read.return_value=SSO if active else {"enabled":False}
                header=av.pulse_header()
                self.assertEqual(base64.b64decode(header["Authorization"].split()[1]),identity)
                read.assert_called_with(19204,"/admin/v1/sso",expected_edge=None)
                read.return_value={"enabled":False} if active else SSO
                self.assertRaises(ValueError,av.pulse_header)
            marker.return_value=True
            read.return_value=dict(SSO,issuer="https://example.invalid")
            self.assertRaises(ValueError,av.pulse_header)
            self.assertRaises(ValueError,av.pulse_header,9999)
            read.return_value=2
            self.assertEqual(av.probe("ready",header)["status"],"ok")
            read.assert_called_with(19220,"/ready")
            read.return_value=dict(policy=dict(version=5,ack=5),billingActive="private")
            self.assertEqual(av.probe("pulse",header,detail=True)["status"],"ValueError")

    def test_window(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{},clear=True), \
             patch.object(av,"pulse_header",return_value={}) as auth, patch.object(av,"probe") as probe:
            path=Path(tmp)/"history"
            for code in (401,403,429):
                probe.return_value=dict(status=f"http_{code}",ms=0)
                self.assertRaises(RuntimeError,av.run,1,output=path)
                self.assertFalse(path.exists())
            self.assertEqual(auth.call_count,3)
            self.assertEqual(probe.call_count,3)
            path.write_text("history")
            self.assertRaises(FileExistsError,av.run,1,output=path)
            self.assertEqual(path.read_text(),"history")
            self.assertEqual(auth.call_count,3)
            self.assertRaises(RuntimeError,av.sample_window,io.StringIO(),{},1)

    def test_redirect_and_size(self):
        requests=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_GET(self):
                requests.append(self.path)
                if self.path=="/redirect":
                    self.send_response(302)
                    self.send_header("Location","/other")
                    self.end_headers()
                else:
                    self.send_response(200)
                    if self.path in ("/slot","/duplicate"):
                        self.send_header("X-Nexus-Edge","warm")
                    if self.path=="/duplicate":self.send_header("X-Nexus-Edge","main")
                    self.end_headers()
                    self.wfile.write(b'[12345]')
        with HTTPServer(("127.0.0.1",0),Handler) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                with self.assertRaises(urllib.error.HTTPError) as error:
                    av.read_local(server.server_port,"/redirect",{"Authorization":"fixture"})
                error.exception.close()
                self.assertRaises(ValueError,av.read_local,server.server_port,"/large",limit=4)
                self.assertEqual(requests,["/redirect","/large"])
                self.assertEqual(av.read_local(server.server_port,"/slot",expected_edge="warm"),[12345])
                for path in ("/slot","/large","/duplicate"):
                    self.assertRaises(ValueError,av.read_local,server.server_port,path,expected_edge="main")
            finally:
                server.shutdown()
                thread.join()


class LogTest(unittest.TestCase):
    def test_restart(self):
        # 在完全独立的目录启动会持续写标准输出与错误的进程，启动、重启、停机都不能落盘。
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for child in ("scripts","runtime",".local"):(root/child).mkdir()
            for name in ("process.py","service_logs.py","service_identity.py"):
                shutil.copyfile(Path(__file__).resolve().parents[1]/"scripts"/name,root/"scripts"/name)
            (root/"runtime"/"mock.py").write_text("""import os,time
from pathlib import Path
for fd in (1,2):
    os.write(fd,b'test output'*1000)
    assert os.path.samestat(os.fstat(fd),os.stat(os.devnull))
Path('.local/started').write_text(str(os.getpid()))
time.sleep(30)
""")
            def action(task):
                subprocess.run([sys.executable,"scripts/process.py",task,"mock"],cwd=root,
                    env={"PATH":os.environ["PATH"]},capture_output=True,timeout=12,check=True)
            path=root/".local"/"mock.log"
            ready=path.with_name("started")
            try:
                for task in ("start","restart"):
                    action(task)
                    for _ in range(80):
                        if ready.exists() and ready.read_text()==path.with_suffix(".pid").read_text():break
                        time.sleep(.05)
                    else:self.fail("子进程输出未连接空设备")
                    self.assertFalse(path.exists())
                    # 模拟上一版本的在用日志，只在确认该实例已停止后回收。
                    path.write_bytes(b"old")
                    ready.unlink()
            finally:
                action("stop")
            self.assertFalse(path.exists())
            self.assertFalse(list((root/".local").glob("*.archive")))

    def test_concurrent_start_and_wrong_process(self):
        """并发启动只能产生一个服务。复用 PID、相同参数的其他工作目录、链接均拒绝。"""
        from concurrent.futures import ThreadPoolExecutor
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for child in ("scripts","runtime",".local","other/runtime"):(root/child).mkdir(parents=True)
            for name in ("process.py","service_logs.py","service_identity.py"):
                source=Path(__file__).resolve().parents[1]/"scripts"/name
                if source.exists():
                    shutil.copyfile(source,root/"scripts"/name)
            script=root/"runtime/mock.py"
            script.write_text("""import os,time
from pathlib import Path
with Path("starts").open("a") as f:f.write(str(os.getpid())+chr(10))
time.sleep(60)
""")
            shutil.copyfile(script,root/"other/runtime/mock.py")
            def invoke(action):
                return subprocess.run([sys.executable,"scripts/process.py",action,"mock"],cwd=root,
                    env={"PATH":os.environ["PATH"]},capture_output=True,timeout=12)
            path=root/".local/mock.pid"
            log=path.with_suffix(".log")
            for cmd,where in ((["-c","import time;time.sleep(30)","runtime/mock.py"],root),
                              (["runtime/mock.py","19107"],root),(["runtime/mock.py"],root/"other")):
                with subprocess.Popen([sys.executable,*cmd],cwd=where,start_new_session=True) as helper:
                    try:
                        path.write_text(str(helper.pid))
                        log.write_text("other")
                        for action in ("start","stop","restart","typo"):
                            self.assertNotEqual(invoke(action).returncode,0)
                            self.assertIsNone(helper.poll())
                            self.assertEqual(path.read_text(),str(helper.pid))
                            self.assertEqual(log.read_text(),"other")
                    finally:
                        if helper.poll() is None:helper.terminate()
            path.unlink()
            path.symlink_to(log)
            self.assertNotEqual(invoke("stop").returncode,0)
            self.assertEqual(log.read_text(),"other")
            path.unlink()
            path.write_text("-1")
            self.assertNotEqual(invoke("stop").returncode,0)
            path.unlink()
            log.unlink()
            (root/"starts").unlink(missing_ok=True)
            try:
                with ThreadPoolExecutor(6) as pool:
                    for result in pool.map(invoke,["start"]*6):
                        self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(invoke("check").returncode,0)
                self.assertEqual((root/"starts").read_text().splitlines(),[path.read_text()])
                stamp=path.with_suffix(".identity")
                original=stamp.read_text()
                stamp.write_text(original+"expired")
                try:
                    self.assertNotEqual(invoke("stop").returncode,0)
                    self.assertTrue(path.exists())
                finally:
                    stamp.write_text(original)
                # 旧进程只有纯数字的 PID，无身份旁文件时仍严格核对进程。
                stamp.unlink()
                self.assertEqual(invoke("check").returncode,0)
            finally:
                stopped=invoke("stop")
                self.assertEqual(stopped.returncode,0,stopped.stderr)
            self.assertFalse(path.exists())
            self.assertFalse(stamp.exists())
            # 子进程自行退出后的遗留记录可以安全回收。
            exited=subprocess.Popen([sys.executable,"-c","pass"])
            exited.wait(timeout=5)
            path.write_text(str(exited.pid))
            stamp.write_text("obsolete")
            log.write_text("stale")
            self.assertEqual(invoke("stop").returncode,0)
            self.assertFalse(any(f.exists() for f in (path,stamp,log)))

    def test_legacy_files(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(service_logs,"LIMIT",4):
            root=Path(tmp)
            path=root/"control.log"
            path.with_suffix(".pid").touch()
            path.write_bytes(b"abcd")
            self.assertEqual(service_logs.large_logs(root),{"control":4})
            path.write_bytes(b"z")
            self.assertEqual(service_logs.large_logs(root),{})
            link=root/"other.log"
            link.symlink_to(path)
            os.link(path,root/"linked.log")
            self.assertEqual(path.read_bytes(),b"z")
            self.assertRaises(ValueError,service_logs.discard_log,link)
            self.assertRaises(ValueError,service_logs.discard_log,path)
            (root/"linked.log").unlink()
            service_logs.discard_log(path)
            service_logs.discard_log(path)
            self.assertFalse(path.exists())


class DiagnosticTest(unittest.TestCase):
    def test_planned_stop_does_not_waive_dual_readiness(self):
        checks={node+"."+probe:dict(status="ok") for node in ("native","docker")
                for probe in ("ready","pulse","targets","gateways","grafana","traces")}
        checks.update(billing=dict(status="ok"),replicas=dict(status="ok"))
        self.assertTrue(doctor.topology(checks)["dualReady"])
        del checks["docker.targets"]
        manifest=dict(revision="r1",roles=dict(native="required",docker="planned-off"))
        report=doctor.topology(checks,manifest)
        self.assertFalse(report["dualReady"])
        self.assertEqual(report["nodes"]["docker"]["firstCheck"],"collection")
        self.assertEqual(doctor.topology(checks)["nodes"]["docker"]["role"],"required")
        with self.assertRaises(ValueError):
            doctor.topology(checks,dict(manifest,roles={"native":"planned-off"}))

    def test_budget(self):
        checks={name+"."+kind:dict(status="ok",version=7,billing=name=="native")
                for name in ("native","docker") for kind in ("pulse","gateways")}
        self.assertEqual(doctor.billing("native",checks)["status"],"ok")
        self.assertEqual(doctor.billing("unknown",checks)["status"],"unknown_owner")
        checks["docker.gateways"]["billing"]=True
        self.assertEqual(doctor.billing("native",checks)["status"],"owner_mismatch")
        checks["docker.gateways"]["version"]=6
        self.assertEqual(doctor.billing("native",checks)["status"],"policy_mismatch")
        checks["docker.pulse"]["status"]="unsynced"
        self.assertEqual(doctor.billing("native",checks)["status"],"unverified")

    def compare(self,*pairs,deep=False):
        # 按库分派响应，禁止依赖并发线程的调度顺序。
        snapshots={name:iter(sides) for name,sides in zip(("nexusai-db-1","nexus-openai-db-1"),zip(*pairs))}
        def read(name,deep):
            return dict(watermark=[1,[[1,"2026-01-02"]]*5],drift=0)|next(snapshots[name])
        with patch.object(doctor,"fingerprint",side_effect=read),patch.object(doctor.time,"sleep"):
            return doctor.replicas(deep=deep)

    def test_replica_difference(self):
        a,b=dict(usage=[1,4]),dict(usage=[1,6])
        self.assertEqual(self.compare((a,b),(a,b)),dict(status="different",differences=["usage"],rechecked=True))
        self.assertEqual(self.compare((a,b),(b,b)),dict(status="ok",differences=[],rechecked=True))
        detail=self.compare((a,b),(a,b),deep=True)["details"]["usage"]
        self.assertEqual(detail,dict(native=1,docker=1,delta=0,cause="content",
                                    nativeDay="2026-01-02",dockerDay="2026-01-02"))
        c=dict(usage=[1,7],watermark=[2,[[1,"2026-01-02"]]*5])
        result=self.compare((a,b),(b,c))
        self.assertEqual((result["status"],result["pending"]),("moving",["usage","watermark"]))
        drift=dict(usage=[1,6],drift=1)
        self.assertEqual(self.compare((drift,drift),(drift,drift))["differences"],["drift"])
        self.assertRaises(ValueError,self.compare,(dict(a,watermark=None),b))
        self.assertRaises(ValueError,self.compare,(dict(a,watermark=[2,[]]),b))

    def test_watermark_date_and_source_counts(self):
        data={name:[0,0] for name in doctor.BILLING_SOURCES}
        days=[[0,None] for _ in doctor.BILLING_SOURCES]
        data.update(watermark=[1,days],drift=0)
        doctor.validate_progress(data)
        days[-1]=[1,"-infinity"]
        self.assertRaises(ValueError,doctor.validate_progress,data)
        data["usage"]=[1,12]
        doctor.validate_progress(data)
        for value in ("2026-02-30","yesterday","20260102","",None):
            days[-1]=[1,value]
            self.assertRaises(ValueError,doctor.validate_progress,data)
        days[-1]=[1,"2026-02-28"]
        days[0]=[1,"-infinity"]
        data["embedding"]=[1,0]
        self.assertRaises(ValueError,doctor.validate_progress,data)

    def test_replica_identifiers(self):
        a=dict(routing=[1,4],deployment_ids=[1,7])
        self.assertEqual(self.compare((a,dict(a,deployment_ids=[1,9]))),
                         dict(status="ok",differences=[],local_deployment_ids_differ=True))
        pair=a,dict(a,routing=[1,5])
        self.assertEqual(self.compare(pair,pair)["differences"],["routing"])

    def test_samples(self):
        values=dict(up=1,nexus_policy=123,nexus_workers_online=2,nexus_budget_owner=0)
        rows=[dict(metric={"node":node,"__name__":key},values=[[5,"0"],[10,str(v)]])
              for node in ("A","B") for key,v in values.items()]
        with patch.object(doctor,"read_local",return_value={"data":{"result":rows}}):
            self.assertEqual(doctor.gateways(False)["status"],"ok")
            rows[-1]["values"][-1][1]="1"
            self.assertEqual(doctor.gateways(False)["status"],"inconsistent")
            rows[-1]["values"].pop()
            self.assertEqual(doctor.gateways(False)["status"],"stale")
            rows.pop()
            self.assertEqual(doctor.gateways(False)["status"],"inconsistent")
            rows.clear()
            self.assertEqual(doctor.gateways(False)["status"],"down")

    def test_optional_targets(self):
        rows=[dict(health="up",labels={"instance":f"127.0.0.1:{p}"})
              for p in (19102,19109,19120,19100,19134,19135,19435)]
        with patch.object(doctor,"read_local",return_value={"data":{"activeTargets":rows}}), \
             patch.object(Path,"exists",return_value=False) as marker:
            self.assertEqual(doctor.targets(False)["status"],"ok")
            marker.return_value=True
            self.assertEqual(doctor.targets(False)["missing"],[8888,19283,19320,19340])

    def test_finance(self):
        checks=dict(billing=dict(owner="native",status="ok"),replicas=dict(status="ok"))
        data=dict(status="ok",ageSeconds=1,missing_invoice=0,unresolved=0,differences=0)
        self.assertTrue(doctor.finance(checks,data)["comparable"])
        for status in ("stale","review","unverified"):
            self.assertFalse(doctor.finance(checks,dict(data,status=status))["comparable"])
        checks["billing"]=dict(status="unverified")
        self.assertFalse(doctor.finance(checks,data)["comparable"])
        self.assertIsNone(doctor.finance(checks,dict(status="stale"))["unresolvedRequests"])

    def test_independent_failures(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(doctor,"OWNER",Path(tmp)/"owner"), \
             patch.object(doctor,"VAULT",Path(tmp)), patch.object(doctor,"large_logs",return_value={}), patch.object(doctor,"probe",return_value=dict(status="ok")), \
             patch.object(doctor,"check_pulse",return_value=dict(status="http_401")) as pulse, \
             patch.object(doctor,"read_local",side_effect=OSError("private")), \
             patch.object(doctor.socket,"create_connection",side_effect=TimeoutError), \
             patch.object(doctor.subprocess,"run") as docker:
            doctor.OWNER.write_text("native")
            docker.return_value.returncode=2
            docker.return_value.stdout=b'{"initialized":true,"sealed":true}'
            report=doctor.diagnose()
            pulse.assert_called_once_with(True)
            self.assertFalse(report["ok"])
            self.assertEqual(report["checks"]["docker.pulse"]["status"],"auth_stopped")
            self.assertEqual(report["checks"]["docker.vault"]["status"],"sealed")
            self.assertEqual(report["checks"]["docker.ready"]["status"],"ok")
            self.assertIn("native.targets",report["issues"])
            self.assertEqual(report["checks"]["billing"]["status"],"unverified")
            self.assertNotIn("private",json.dumps(report))


if __name__=="__main__":
    unittest.main()
