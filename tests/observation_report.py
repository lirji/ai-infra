"""脱机验证逐轮核对、撤权及回收结果。不得占用真实试点端口或操作 Docker。"""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import observation
import monitor_observation as sampler


def row(i):
    return dict(index=i,timestamp=1000+i*60,
                checks=[dict(route=r,result="match",micros=str(10+i)) for r in sorted(observation.ROUTES)])


class ObservationTest(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.history=self.root/"monitor.jsonl"
        self.proof=self.root/"monitor-result.json"

    def write(self,rows):
        self.history.write_text("".join(json.dumps(item)+"\n" for item in rows))

    def test_bad_window(self):
        for bad in (dict(index=3),dict(timestamp=1091),dict(timestamp=999)):
            self.write([row(0),dict(row(1),**bad)])
            self.assertEqual(observation.summarize(self.root,1100)["status"],"gap")
        for change,code in ((dict(route="live"),"mismatch"),(dict(result="local_only"),"mismatch"),
                            (dict(micros="-1"),"invalid"),(dict(micros=None),"invalid")):
            changed=row(1)
            changed["checks"][0].update(change)
            self.write([row(0),changed])
            self.assertEqual(observation.summarize(self.root,1061)["status"],code)
        self.history.write_text(json.dumps(row(0)))
        self.assertEqual(observation.summarize(self.root,1000)["status"],"invalid")
        self.write([row(0)])
        self.assertEqual(observation.summarize(self.root,1091)["status"],"stale")
        self.assertEqual(observation.summarize(self.root,1061)["status"],"running")

    def test_full_window(self):
        self.write(map(row,range(1441)))
        last=row(1440)["timestamp"]
        self.assertEqual(observation.summarize(self.root,last)["status"],"finishing")
        self.assertEqual(observation.summarize(self.root,last+121)["status"],"unverified")
        data=dict(run=self.root.name,duration=86400,rounds=1441,last=last,route="overview",result="local_only")
        for override in (dict(run="other"),dict(duration=5),dict(last=last-1),dict(result="match")):
            self.proof.write_text(json.dumps({**data,**override}))
            self.assertEqual(observation.summarize(self.root,last+300)["status"],"unverified")
        self.proof.write_text(json.dumps(data))
        report=observation.summarize(self.root,last+300)
        self.assertEqual((report["status"],report["rounds"],report["matches"]),("passed",1441,5764))
        self.assertEqual(report["p95_us"]["live"],1378)

    def smoke(self,revoke="local_only"):
        # 让真实采样器读写临时目录。模拟的控制面只输出四个固定入口的决定。
        log=self.root/"control.log"
        log.touch()
        probe=Mock(returncode=0)
        probe.poll.return_value=None
        def call(url,*args,**kwargs):
            route="bootstrap" if "bootstrap" in url else url.rsplit("/",1)[1]
            result=revoke if probe.communicate.called else "match"
            with log.open("a") as f:
                f.write(f"monitor-shadow route={route} result={result} micros=15\n")
            if route=="bootstrap":
                res=io.StringIO('{"id":"fixture"}')
                res.headers={"Set-Cookie":"test=fixture"}
                return res
            if route=="tenancy":return {"projects":[{"id":1,"permissions":["MONITOR"]}]}
        with patch.object(sampler,"call",call),patch.object(sampler.time,"sleep"), \
             patch.object(sampler.time,"time",side_effect=[2000,2000,2000,2005,2005]),contextlib.redirect_stdout(io.StringIO()):
            sampler.sample("fixture",1,self.root,5,lambda:{},probe)

    def test_revoke(self):
        self.assertRaises(RuntimeError,self.smoke,"match")
        self.assertFalse((self.root/"monitor-revoked.tmp").exists())

    def test_smoke(self):
        self.smoke()
        self.assertFalse(self.proof.exists())
        (self.root/"monitor-revoked.tmp").rename(self.proof)
        self.assertEqual(observation.summarize(self.root,2010,True)["status"],"passed")
        self.assertNotEqual(observation.summarize(self.root,2010)["status"],"passed")
        self.assertNotIn("fixture",self.history.read_text())

    def test_cli(self):
        self.write([row(0)])
        path=Path(__file__).resolve().parents[1]/"scripts"/"nexus"
        for content,status in (("sensitive content","invalid"),(json.dumps(row(0))+"\n","stale")):
            self.history.write_text(content)
            run=subprocess.run([path,"observation",self.root,"--json"],capture_output=True,text=True)
            self.assertEqual(run.returncode,1)
            self.assertEqual(json.loads(run.stdout)["status"],status)
            self.assertNotIn("sensitive",run.stdout+run.stderr)


if __name__=="__main__":unittest.main()
