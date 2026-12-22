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

    def test_preflight(self):
        path=self.root/"monitor-preflight.json"
        path.write_text(json.dumps(dict(duration=86400,status=503,kind="http",text="private")))
        report=observation.summarize(self.root,1100)
        self.assertEqual(report["status"],"preflight_failed")
        self.assertEqual(report["rounds"],0)
        self.assertEqual(report["diagnostic"],dict(kind="http",status=503))
        self.write([row(0)])
        self.assertEqual(observation.summarize(self.root,1100)["status"],"invalid")

    def test_shadow_failure_with_successful_http(self):
        failed=row(1)
        failed["checks"][0].update(result="unavailable",reason="timeout")
        failed["diagnostic"]=dict(kind="response",load_milli=12000,gc_us=87,unsafe="raw")
        self.write([row(0),failed])
        data=observation.summarize(self.root,1061)
        self.assertEqual(data["status"],"unavailable")
        self.assertEqual(data["diagnostic"],dict(kind="response",load_milli=12000,gc_us=87))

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

    def test_failed_checks(self):
        for reason in ("busy","unavailable","central_only","local_only","mixed"):
            changed=row(1)
            changed["checks"][0].update(result=reason,micros="1518121",request="private")
            self.write([row(0),changed])
            report=observation.summarize(self.root,1061)
            self.assertEqual(report["status"],reason if reason in {"busy","unavailable"} else "mismatch")
            self.assertEqual((report["rounds"],report["matches"],report["failed_round"]),(1,4,2))
            self.assertEqual(report["p95_us"]["bootstrap"],10)
            self.assertEqual(report["failures"],[dict(route="bootstrap",result=reason,micros=1518121)])
        changed["checks"][1]["result"]="busy"
        self.write([changed | dict(index=0)])
        report=observation.summarize(self.root,1061)
        self.assertEqual(report["status"],"mismatch")
        self.assertEqual(len(report["failures"]),2)
        changed["checks"][1]["result"]="private"
        self.write([changed | dict(index=0)])
        self.assertEqual(observation.summarize(self.root,1061)["status"],"invalid")

    def test_failure_timing(self):
        changed=row(0)
        changed["checks"][0].update(result="unavailable")
        self.write([changed])
        legacy=observation.summarize(self.root,1001)
        self.assertNotIn("stage_us",legacy)
        self.assertEqual(legacy["failed_at"],1000)
        self.write([dict(changed,stage_us={"bootstrap":1234})])
        timed=observation.summarize(self.root,1001)
        self.assertEqual(timed["stage_us"],{"bootstrap":1234})
        self.assertEqual(timed["status"],"unavailable")
        for spans in ({"private":20},{"live":True},{"live":-1},{"overview":"private"},None):
            self.write([dict(changed,stage_us=spans)])
            self.assertEqual(observation.summarize(self.root,1001)["status"],"invalid")

    def test_sanitized_reason(self):
        sample=row(0)
        for reason in ("timeout","private"):
            parts=sampler.decisions(io.StringIO(
                f"monitor-shadow route=bootstrap result=unavailable request=private micros=100 reason={reason}\n"))
            sample["checks"][0]=parts[0]
            self.write([sample])
            report=observation.summarize(self.root,1001)
            self.assertEqual(report["failures"][0].get("reason"),"timeout" if reason=="timeout" else None)
            self.assertNotIn("private",json.dumps(report))

    def test_request_failure(self):
        (self.root/"control.log").touch()
        probe=Mock()
        probe.poll.return_value=None
        with patch.object(sampler,"call",side_effect=AssertionError("private")) as request, \
             patch.object(sampler.time,"time",return_value=2000),self.assertRaisesRegex(RuntimeError,"bootstrap"):
            sampler.sample("fixture",1,self.root,86400,lambda:{},probe)
        request.assert_called_once()
        timings=observation.summarize(self.root,2001)["stage_us"]
        self.assertEqual(set(timings),{"renew","bootstrap"})
        self.assertTrue(all(type(n) is int and n>=0 for n in timings.values()))
        report=observation.summarize(self.root,2001)
        self.assertEqual((report["status"],report["route"],report["failed_round"]),("request_failed","bootstrap",1))
        self.assertNotIn("private",self.history.read_text())
        self.assertFalse((self.root/"monitor-revoked.tmp").exists())
        self.write([dict(index=0,timestamp=2000,failed_request="private")])
        self.assertEqual(observation.summarize(self.root,2001)["status"],"invalid")

    def test_request_evidence(self):
        diag=sampler.failure(AssertionError(("private",503,200)),{"gc_us":1},{"gc_us":9,"busy_threads":7})
        self.assertEqual(diag,dict(kind="http",status=503,gc_us=8,busy_threads=7))
        self.write([dict(index=0,timestamp=1000,failed_request="tenancy",
                         diagnostic=dict(diag,reason="private",decision="unavailable",headers="private"))])
        out=observation.summarize(self.root,1001)
        self.assertEqual(out["diagnostic"],dict(diag,decision="unavailable"))
        self.assertEqual(sampler.failure(TimeoutError(),{},{}),dict(kind="timeout"))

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
        first,last=map(json.loads,self.history.read_text().splitlines())
        self.assertEqual(set(first["stage_us"]),observation.ROUTES|{"renew"})
        self.assertEqual(set(last["stage_us"]),observation.ROUTES)
        self.assertFalse(self.proof.exists())
        (self.root/"monitor-revoked.tmp").rename(self.proof)
        self.assertEqual(observation.summarize(self.root,2010,True)["status"],"passed")
        self.assertNotEqual(observation.summarize(self.root,2010)["status"],"passed")
        self.assertNotIn("fixture",self.history.read_text())

    def test_select_window(self):
        for name,duration in (("iam-day","86400"),("iam-short","5")):
            path=self.root/name
            path.mkdir()
            (path/"monitor-duration").write_text(duration)
            (path/"monitor.jsonl").touch()
        self.assertEqual(observation.latest(self.root,False).name,"iam-day")
        self.assertEqual(observation.latest(self.root,True).name,"iam-short")
        old=self.root/"iam-short"
        (old/"monitor-duration").unlink()
        (old/"monitor-result.json").write_text(json.dumps(dict(duration=5)))
        self.assertEqual(observation.latest(self.root,False).name,"iam-day")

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
