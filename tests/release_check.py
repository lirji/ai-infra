"""发布核验的负例不需要实际接触工作区或读取服务配置。"""
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import release_check as check
from release_check import Container, Image, Report, RUNTIME, worker_versions


TOP="sha256:"+"a"*64
PLATFORM="sha256:"+"b"*64
OLD="sha256:"+"c"*64
IMAGE=Image(TOP,PLATFORM)
APP=Container("fixture",RUNTIME,"edge","running","healthy","none",TOP,PLATFORM)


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
            with ZipFile(active,"a") as z:z.writestr("BOOT-INF/classes/bridge.class",b"extra")
            self.assertTrue(check.control_package(True))
            with ZipFile(standard,"w") as z:z.writestr("BOOT-INF/classes/mapper/Store.xml",b"changed")
            self.assertFalse(check.control_package(True))
            files={"/app/control.jar":active}
            with patch.object(check,"docker",return_value="0"*64+"  /app/control.jar"):
                self.assertFalse(check.verify_files("fixture",files))
            with patch.object(check,"docker",return_value=check.digest(active.read_bytes())+"  /app/control.jar"):
                self.assertTrue(check.verify_files("fixture",files))

    def test_no_command_arguments_in_report(self):
        report=Report()
        def fail():
            raise subprocess.CalledProcessError(2,["test","private-value"])
        report.check("inventory",fail)
        self.assertNotIn("private-value",json.dumps(report.result()))
        self.assertEqual(report.issues,["inventory"])


if __name__=="__main__":
    unittest.main()
