"""发布核验的负例不需要实际接触工作区或读取服务配置。"""
from dataclasses import replace
import contextlib
import json
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import release_check as check
import cutover
from release_check import Container, Image, Report, RUNTIME, worker_versions


TOP="sha256:"+"a"*64
PLATFORM="sha256:"+"b"*64
OLD="sha256:"+"c"*64
IMAGE=Image(TOP,PLATFORM)
APP=Container("fixture",RUNTIME,"edge","running","healthy","none",TOP,PLATFORM)


class CutoverTest(unittest.TestCase):
    def setUp(self):
        self.clock=0
        # Python 3.10 也要在异常退出时按获取的逆序释放锁和模拟对象。
        stack=contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        stack.enter_context(patch.object(cutover.time,"monotonic",side_effect=lambda:self.clock))
        stack.enter_context(patch.object(cutover.Path,"read_text",return_value="native"))
        stack.enter_context(patch.object(cutover,"pulse_header",return_value={"Authorization":"private"}))
        stack.enter_context(patch.dict(cutover.os.environ,{},clear=True))

    def measure(self,change,step=1):
        def sample(kind,header,*,native,detail):
            self.assertEqual(bool(header),kind=="pulse")
            result=dict(status="ok",ms=10+self.clock,billing=native)
            if not native and self.clock==1:change(kind,result)
            return result
        def wait(seconds):
            self.clock+=step
        self.clock=0
        with patch.object(cutover,"probe",side_effect=sample):
            result=cutover.measure(4,wait)
        self.assertNotIn("private",json.dumps(result))
        return result

    def test_count_only_success_and_detect_gap(self):
        healthy=self.measure(lambda k,row:None)
        self.assertTrue(healthy["ok"])
        self.assertEqual(healthy["rounds"],4)
        report=self.measure(lambda k,row:row.update(status="single" if k=="ready" else "http_502",ms=999))
        self.assertFalse(report["ok"])
        self.assertEqual(report["counts"]["docker_ready"],{"ok":3,"single":1})
        self.assertEqual(report["counts"]["docker_pulse"],{"ok":3,"http_502":1})
        self.assertEqual(report["success_p95_ms"]["docker_pulse"],13)
        gap=self.measure(lambda k,row:None,step=2)
        self.assertFalse(gap["ok"])
        self.assertEqual(gap["gaps"],2)
        self.assertEqual(gap["incidents"][0],dict(offset_ms=0,probe="sampler",status="gap",ms=2000))
        self.assertEqual(report["incidents"][0],dict(offset_ms=1000,probe="docker_pulse",status="http_502",ms=999))
        slow=self.measure(lambda k,row:row.update(ms=1001,body="private"))
        self.assertFalse(cutover.performance(slow))
        self.assertEqual(slow["incidents"][0]["status"],"slow")

    def test_stop_on_auth_or_budget_change(self):
        for code in ("http_401","http_403","http_429","owner_changed"):
            def refusal(kind,row):
                if kind=="pulse":
                    if code=="owner_changed":row["billing"]=True
                    else:row["status"]=code
            report=self.measure(refusal)
            self.assertEqual(report["stopped"],"docker_pulse "+code)
            self.assertFalse(report["ok"])
            self.assertEqual(report["rounds"],2)


class ReleaseTest(unittest.TestCase):
    def test_images(self):
        self.assertEqual(IMAGE.compare(TOP,PLATFORM),"exact")
        report=Report()
        report.check_image("edge",replace(APP,image=OLD),IMAGE)
        self.assertTrue(report.result()["ok"])
        self.assertEqual(report.equivalent,["edge"])
        for item in (replace(APP,manifest=OLD),replace(APP,image=OLD,manifest=""),replace(APP,image="")):
            self.assertEqual(IMAGE.compare(item.image,item.manifest),"drift")
        report.check_image("edge",replace(APP,manifest=OLD,health=""),IMAGE)
        self.assertEqual(report.issues,["edge image","edge healthcheck"])

    def test_checks_include_unhealthy_and_logging(self):
        required={(RUNTIME,"edge"),(RUNTIME,"gateway")}
        report=Report()
        items=[APP,replace(APP,status="exited",health="unhealthy",logging="json-file")]
        report.containers(required,items)
        for reason in ("missing","status","duplicate","logs"):
            self.assertTrue(any(issue.endswith(reason) for issue in report.issues))
        self.assertFalse(report.result()["ok"])

    def test_workers(self):
        replicas=[2,2,2,3,3]
        rows=[["Running","true","docker-pullable://local/gateway@"+v] for v in (TOP,OLD)]
        def verify(counts,pods,old=PLATFORM):
            return worker_versions(IMAGE,"linux/arm64",counts,pods,lambda value,platform:old)
        self.assertEqual(verify(replicas,rows),2)
        self.assertFalse(verify(replicas,rows,OLD))
        for malformed in (rows[1:],rows+[rows[0]],[["Pending","false",TOP],rows[0]],
                          [["Running","true","missing"],rows[0]]):
            self.assertFalse(verify(replicas,malformed))
        for stale in ([2,1,2,3,3],[2,2,1,3,3],[2,2,2,3,2],[0,0,0,2,2]):
            self.assertFalse(verify(stale,rows))

    def test_changed_backend_and_mount(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(check,"ROOT",Path(tmp)):
            standard=Path(tmp)/"control/target/control-1.0-SNAPSHOT.jar"
            active=Path(tmp)/".local/nexus-sso/control.jar"
            for file in (standard,active):
                file.parent.mkdir(parents=True)
                with ZipFile(file,"w") as z:
                    z.writestr("BOOT-INF/classes/mapper/Store.xml",b"current")
            self.assertFalse(check.control_package(True))
            with ZipFile(active,"a") as z:
                z.writestr("BOOT-INF/classes/ai/nexus/PlatformMonitorScope.class",b"extra")
                z.writestr("BOOT-INF/classes/META-INF/services/ai.nexus.MonitorScope",b"ai.nexus.PlatformMonitorScope")
                z.writestr("BOOT-INF/classes/com/lrj/authz/sdk/CentralAccessClient.class",b"sdk")
            self.assertTrue(check.control_package(True))
            with ZipFile(standard,"w") as z:z.writestr("BOOT-INF/classes/mapper/Store.xml",b"changed")
            self.assertFalse(check.control_package(True))
            files={"/app/control.jar":active}
            with patch.object(check,"docker",return_value="0"*64+"  /app/control.jar"):
                self.assertFalse(check.verify_files("fixture",files))
            with patch.object(check,"docker",return_value=check.digest(active.read_bytes())+"  /app/control.jar"):
                self.assertTrue(check.verify_files("fixture",files))

    def test_artifact_drift(self):
        import warnings
        with tempfile.TemporaryDirectory() as tmp,patch.object(check,"ROOT",Path(tmp)):
            standard=Path(tmp)/"control/target/control-1.0-SNAPSHOT.jar"
            active=Path(tmp)/".local/docker-build/java/control.jar"
            for file in (standard,active):file.parent.mkdir(parents=True)
            def write(file,dependency=b"current",extra=None):
                with ZipFile(file,"w") as z:
                    z.writestr("BOOT-INF/classes/app.class",b"app")
                    z.writestr("BOOT-INF/lib/db.jar",dependency)
                    if extra:z.writestr(extra,b"unexpected")
            write(standard)
            write(active)
            self.assertTrue(check.control_package(False))
            write(active,b"old")
            self.assertFalse(check.control_package(False))
            write(active,extra="BOOT-INF/classes/db/migration/V50__extra.sql")
            self.assertFalse(check.control_package(False))
            with warnings.catch_warnings():
                warnings.simplefilter("ignore",UserWarning)
                write(active,extra="BOOT-INF/classes/app.class")
            self.assertRaises(ValueError,check.control_package,False)

    def test_incomplete_roll(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(check,"ROOT",Path(tmp)), \
             patch.object(check,"read_local",return_value={"enabled":False}) as read, \
             patch.object(check,"check_sso"),patch.object(check,"docker",return_value="") as docker:
            local=Path(tmp)/".local"
            local.mkdir()
            self.assertTrue(check.handoff_done("native"))
            read.assert_called_with(19104,"/admin/v1/sso",expected_edge="main")
            for name in ("warm-edge.jar","warm-edge.active","warm-edge.pid","roll.lock","standby.active"):
                path=local/name
                path.touch()
                self.assertFalse(check.handoff_done("native"))
                path.unlink()
            self.assertTrue(check.handoff_done("docker"))
            read.assert_called_with(19204,"/admin/v1/sso",expected_edge="main")
            docker.return_value="leftover"
            self.assertFalse(check.handoff_done("docker"))
            docker.side_effect=["",subprocess.CalledProcessError(1,["test"])]
            self.assertRaises(subprocess.CalledProcessError,check.handoff_done,"docker")
            read.side_effect=ValueError("unexpected upstream")
            self.assertRaises(ValueError,check.handoff_done,"native")

    def test_no_command_arguments_in_report(self):
        report=Report()
        def fail():
            raise subprocess.CalledProcessError(2,["test","private-value"])
        report.check("inventory",fail)
        self.assertNotIn("private-value",json.dumps(report.result()))
        self.assertEqual(report.issues,["inventory"])


if __name__=="__main__":
    unittest.main()
