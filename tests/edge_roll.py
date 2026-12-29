"""交接顺序、异常分界、恢复与归属检查，不接触真实工作区。"""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import edge_roll as roll


class Fixture:
    native=True
    site=19104
    def __init__(self):
        self.history=[]
        self.fail=None
        self.warm=False
        self.running=False

    def record(self,event):
        self.history.append(event)
        if self.fail==event:
            raise OSError("fixture")

    def start(self):
        assert not self.running
        self.record("start")
        self.running=True

    def route(self,warm):
        self.warm=warm
        self.record("to_warm" if warm else "to_main")

    def validate(self,warm,expected,headers):
        assert self.running
        self.record("warm" if warm else "main")
        return {"policy":{"version":5,"ack":5},"billingActive":self.native}

    def restart(self):
        assert self.running and self.warm
        self.record("restart")

    def stop(self,expected):
        assert not self.warm
        self.record("stop")
        self.running=False


class RollTest(unittest.TestCase):
    def setUp(self):
        self.app=Fixture()
        # Python 3.10 也要在异常退出时按获取的逆序释放锁和模拟对象。
        stack=contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        stack.enter_context(patch.object(roll,"idle",side_effect=lambda app:app.record("idle")))
        stack.enter_context(patch.object(roll,"file_hash",return_value="expected"))
        stack.enter_context(patch.object(roll,"read_local",return_value={"enabled":False}))
        stack.enter_context(patch.object(roll,"check_sso"))
        stack.enter_context(patch.object(roll.time,"sleep"))
        self.probe=stack.enter_context(patch.object(roll,"probe",side_effect=self.sample))

    def sample(self,kind,headers,*,native,expected_edge=None,detail=False):
        if kind=="ready":return {"status":"ok","ms":12}
        if native!=self.app.native:
            self.assertEqual((headers,expected_edge),({"peer":True},"main"))
            return dict(status="ok",billing=native,ms=20,version=3)
        self.assertEqual(expected_edge,"warm" if self.app.warm else "main")
        self.app.record("web_"+expected_edge)
        return dict(status="ok",billing=native,ms=20,version=5)

    def execute(self,resume=False):
        roll.handoff(self.app,"expected",{},resume,None if resume else {"peer":True})

    def test_both_paths(self):
        for native in (True,False):
            self.app=Fixture()
            self.app.native=native
            self.execute()
            self.assertEqual(self.app.history,["start","warm","to_warm"]+["web_warm"]*3+
                             ["idle","restart","main","to_main"]+["web_main"]*3+["stop"])

    def test_before_change_never_stop_main(self):
        for stage in ("warm","to_warm","web_warm","idle"):
            self.app=Fixture()
            self.app.fail=stage
            self.assertRaises(OSError,self.execute)
            self.assertNotIn("restart",self.app.history)
            self.assertEqual(self.app.history[-2:],["to_main","stop"])
            self.assertFalse(self.app.running)
        with patch.object(roll,"file_hash",return_value="new"):
            self.app=Fixture()
            self.assertRaises(roll.Refused,self.execute)
            self.assertNotIn("restart",self.app.history)

    def test_after_change_keep_verified_route_and_resume(self):
        for stage in ("restart","main","to_main","web_main"):
            self.app=Fixture()
            self.app.fail=stage
            self.assertRaises(OSError,self.execute)
            self.assertTrue(self.app.warm and self.app.running)
            self.assertNotIn("stop",self.app.history)
            self.app.fail="warm"
            self.assertRaises(OSError,self.execute,True)
            self.assertTrue(self.app.warm and self.app.running)
            self.app.fail=None
            self.execute(True)
            self.assertEqual(self.app.history.count("start"),1)
            self.assertFalse(self.app.warm or self.app.running)

    def test_reject_does_not_repeat_credentials(self):
        for result in (dict(status="http_401"),dict(status="http_429"),dict(status="ok",billing=False)):
            self.app=Fixture()
            self.probe.reset_mock()
            self.probe.side_effect=None
            self.probe.return_value=result
            self.assertRaises(roll.Refused,self.execute)
            self.assertEqual(self.probe.call_count,1)
            self.assertNotIn("restart",self.app.history)
            self.assertFalse(self.app.warm or self.app.running)

    def test_slow_success_aborts_and_switches_back(self):
        for slot in ("warm","main"):
            self.app=Fixture()
            def slow(*args,**kwargs):
                sample=self.sample(*args,**kwargs)
                if kwargs["native"] and kwargs.get("expected_edge")==slot:sample["ms"]=1001
                return sample
            self.probe.side_effect=slow
            self.assertRaises(roll.Refused,self.execute)
            self.assertEqual(self.app.warm,slot=="main")
            self.assertEqual(self.app.running,slot=="main")
            self.assertEqual("restart" in self.app.history,slot=="main")

    def test_peer_regression_during_warmup(self):
        for kind,change in (("ready",dict(status="single")),("pulse",dict(status="http_401")),
                            ("pulse",dict(ms=1001)),("pulse",dict(billing=True))):
            self.app=Fixture()
            failures=[]
            def sample(which,headers,**kwargs):
                row=self.sample(which,headers,**kwargs)
                if not kwargs["native"] and which==kind:
                    failures.append(which)
                    row.update(change)
                return row
            self.probe.side_effect=sample
            self.assertRaises(roll.Refused,self.execute)
            self.assertEqual(failures,[kind])
            self.assertNotIn("restart",self.app.history)
            self.assertFalse(self.app.warm or self.app.running)

    def test_old_policy_on_route(self):
        for slot in ("warm","main"):
            self.app=Fixture()
            def sample(kind,headers,**kwargs):
                row=self.sample(kind,headers,**kwargs)
                if kwargs["native"] and kwargs.get("expected_edge")==slot:row["version"]=4
                return row
            self.probe.side_effect=sample
            self.assertRaises(roll.Refused,self.execute)
            self.assertEqual(self.app.warm,slot=="main")
            self.assertEqual(self.app.running,slot=="main")

    def test_ownership(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=roll.Native()
            app.pid=Path(tmp)/"pid"
            app.marker=Path(tmp)/"marker"
            app.pid.write_text("56789")
            app.marker.write_text("12345")
            self.assertRaises(roll.Refused,app.route,False)
            self.assertEqual(app.marker.read_text(),"12345")
            app.marker.unlink()
            app.marker.symlink_to(app.pid)
            self.assertRaises(ValueError,app.route,False)
            self.assertTrue(app.marker.is_symlink())
        app=roll.Docker()
        app.pod="abc"
        app.warm="123"
        with patch.object(roll,"docker",return_value="unexpected") as runner,patch.object(app,"active",return_value=False):
            self.assertRaises(roll.Refused,app.stop,"expected")
            self.assertEqual(runner.call_count,1)
            self.assertEqual(runner.call_args.args[0],"inspect")

    def test_concurrent_change(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(roll,"LOCAL",Path(tmp)), \
             patch.object(roll,"run",return_value="desktop-linux"):
            (Path(tmp)/"openai-profile").touch()
            (Path(tmp)/"budget").mkdir()
            with (Path(tmp)/"budget/switch.lock").open("a") as held:
                roll.fcntl.flock(held,roll.fcntl.LOCK_EX|roll.fcntl.LOCK_NB)
                self.assertRaises(BlockingIOError,roll.execute,self.app,False)
            self.assertEqual(self.app.history,[])

    def test_no_credentials_in_child_environment(self):
        with patch.dict(os.environ,{"ADMIN_PASSWORD":"test","OPENAI_API_KEY":"test"}), \
             patch.object(subprocess,"check_output",return_value="") as command:
            roll.service("check","edge")
            child=command.call_args.kwargs["env"]
            for key in ("OPENAI_API_KEY","ADMIN_PASSWORD"):
                self.assertNotIn(key,child)


if __name__=="__main__":
    unittest.main()
