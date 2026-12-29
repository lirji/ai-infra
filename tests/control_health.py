"""换版探针用合成响应模拟拒绝。没有真实账号、容器或运行工作区请求。"""
from http.server import BaseHTTPRequestHandler, HTTPServer
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import URLError


sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import control_health as health


SUCCESS=dict(policy=dict(version=4,ack=4),billingActive=True)
DOCKER=dict(SUCCESS,billingActive=False)
CID="a"*64


class Rejected(BaseHTTPRequestHandler):
    """真实回环 HTTP，跳转仍指向同一临时监听器，以便发现跟随重试。"""
    def do_GET(self):
        self.server.calls.append((self.path,"Authorization" in self.headers))
        sso=self.path=="/admin/v1/sso"
        self.send_response(200 if sso else self.server.status)
        if not sso and self.server.status==302:
            self.send_header("Location","/redirected")
        self.end_headers()
        self.wfile.write(b'{"enabled":false}' if sso else b"private error body")

    def log_message(self,*args):
        pass


class ControlHealthTest(unittest.TestCase):
    def setUp(self):
        # Python 3.10 也要在异常退出时按获取的逆序释放锁和模拟对象。
        stack=contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.sleep=stack.enter_context(patch.object(health.time,"sleep"))

    def test_native_rejection_or_redirect_once(self):
        with HTTPServer(("127.0.0.1",0),Rejected) as server:
            port=server.server_port
            worker=threading.Thread(target=server.serve_forever,args=(.02,),daemon=True)
            worker.start()
            try:
                listeners=subprocess.CompletedProcess([],0,f"n127.0.0.1:{port}\n")
                with patch.dict(health.NATIVE,control=port),patch.object(health.subprocess,"run",return_value=listeners), \
                     patch.object(health,"login_header",return_value={"Authorization":"test"}):
                    for code in (401,403,429,302,400):
                        server.calls=[]
                        server.status=code
                        with self.assertRaises(health.Refused) as failure:
                            health.wait(lambda:health.native_pulse("control",os.getpid()),True)
                        self.assertNotIn("private",str(failure.exception))
                        self.assertEqual(server.calls,[("/admin/v1/sso",False),(health.PULSE,True)])
            finally:
                server.shutdown()
                worker.join()
        self.sleep.assert_not_called()

    def test_wait_for_listener_without_credentials(self):
        with patch.object(health.subprocess,"run",return_value=subprocess.CompletedProcess([],0,"n127.0.0.1:9999\n")), \
             patch.object(health,"login_header") as password,patch.object(health,"read_local") as request:
            self.assertIs(health.native_pulse("control",os.getpid()),health.PENDING)
            request.assert_not_called()
            password.assert_not_called()

    def test_docker_terminal_response(self):
        for code in (b"401",b"403",b"429",b"302"):
            # 限长或超时仍应先判定已经收到的状态。
            for rc in (0,28,63):
                response=subprocess.CompletedProcess([],rc,b"private body\n"+code)
                with patch.dict(os.environ,ADMIN_PASSWORD="secret-not-for-cli",TEAM_PASSWORD="secret-not-for-cli"), \
                     patch.object(health.subprocess,"run",return_value=response) as command:
                    with self.assertRaises(health.Refused) as failure:
                        health.wait(lambda:health.docker_pulse("control-peer",CID),False)
                    self.assertEqual(command.call_count,1)
                    self.assertNotIn("private",str(failure.exception))
                    self.assertNotIn("secret-not-for-cli",str(command.call_args))
                    self.assertNotIn("ADMIN_PASSWORD",command.call_args.kwargs["env"])
                    self.assertIn("19135",command.call_args.args[0])
        self.sleep.assert_not_called()

    def test_docker_curl_status_and_recovery(self):
        good=json.dumps(DOCKER).encode()+b"\n200"
        replies=[subprocess.CompletedProcess([],rc,raw) for rc,raw in
                 ((7,b"\n000"),(0,b"busy\n503"),(0,good),(0,good),(0,good),(0,good),(0,good))]
        with patch.object(health.subprocess,"run",side_effect=replies) as command, \
             patch.object(health,"read_local",side_effect=[2,1,2,2,2]):
            health.wait(lambda:health.docker_pulse("control",CID),False)
            self.assertEqual(command.call_count,7)
        with patch.object(health.subprocess,"run") as command:
            self.assertRaises(health.Refused,health.docker_pulse,"control","control")
            command.assert_not_called()

    def test_three_stable_pulses_and_bounded_wait(self):
        pending=dict(SUCCESS,policy=dict(version=4,ack=3))
        fetch=Mock(side_effect=[URLError(ConnectionRefusedError()),SUCCESS,TimeoutError(),
                               SUCCESS,SUCCESS,pending,SUCCESS,SUCCESS,SUCCESS])
        health.wait(fetch,True)
        self.assertEqual(fetch.call_count,9)
        fetch=Mock(return_value=health.PENDING)
        self.assertRaises(health.Refused,health.wait,fetch,False)
        self.assertEqual(fetch.call_count,12)
        with patch.object(health.time,"monotonic",side_effect=[0,0,91]):
            fetch=Mock(return_value=health.PENDING)
            self.assertRaises(health.Refused,health.wait,fetch,True)
            self.assertEqual(fetch.call_count,1)

    def test_slow_success_stops(self):
        fetch=Mock(return_value=SUCCESS)
        with patch.object(health.time,"perf_counter",side_effect=[0,1.01]):
            self.assertRaises(health.Refused,health.wait,fetch,True)
        fetch.assert_called_once()

    def test_wrong_owner_or_malformed_status(self):
        for data in (DOCKER,dict(SUCCESS,billingActive=1),dict(SUCCESS,policy=dict(version=True,ack=1)),None):
            fetch=Mock(return_value=data)
            with self.assertRaises((health.Refused,ValueError,TypeError)):
                health.wait(fetch,True)
            self.assertEqual(fetch.call_count,1)


class NativeIdle(unittest.TestCase):
    def test_busy_or_failed_probe_stops_before_handoff(self):
        import shutil
        import tempfile
        for first,second in (("1","0"),("0","1"),("0","failed"),("0","unknown"),("0","early"),("0","late")):
            with self.subTest(first=first,second=second),tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                local=root/".local"
                (local/"budget").mkdir(parents=True)
                (local/"budget/owner").write_text("native")
                (local/"openai-profile").touch()
                for name in ("edge","gateway","peer"):
                    for suffix in (".pid",".rolling"):
                        (local/(name+suffix)).write_text(str(os.getpid()))
                scripts=root/"scripts"
                scripts.mkdir()
                for name in ("roll-native-control","release-idle.sql"):
                    shutil.copy(Path("scripts")/name,scripts/name)
                # 只在临时目录模拟进程和数据库。失败命令即使已经输出零也不能放行。
                (scripts/"env.sh").write_text("""
docker(){
  if [[ $1 == context ]];then echo desktop-linux; return;fi
  local value=$FIRST
  if [[ -e calls ]];then value=$SECOND;fi
  if [[ $value == early || $value == late ]];then echo 0;return;fi
  if [[ $value == failed ]];then echo 0;return 1;fi
  echo "$value"
}
python3(){
  if [[ $1 == scripts/process.py ]];then
    echo "$2 $3" >>calls
    if [[ $2 == start ]];then echo 1234 >.local/standby-control.pid;fi
  fi
  if [[ $1 == scripts/control_health.py && $3 == edge ]];then
    if [[ $SECOND == early ]] || grep -q 'restart control' calls;then return 1;fi
  fi
  return 0
}
""")
                run=subprocess.run(["bash","scripts/roll-native-control"],cwd=root,
                                   env=dict(PATH=os.environ["PATH"],FIRST=first,SECOND=second),
                                   capture_output=True,timeout=5)
                self.assertNotEqual(run.returncode,0)
                self.assertEqual((local/"standby.active").exists(),second=="late")
                self.assertFalse((local/"roll.lock").exists())
                calls=root/"calls"
                if second in ("early","late"):
                    history=calls.read_text()
                    self.assertEqual("restart control" in history,second=="late")
                    self.assertEqual("stop standby-control" in history,second=="early")
                elif first=="1":self.assertFalse(calls.exists())
                else:self.assertEqual(calls.read_text().splitlines(),["check control","start standby-control",
                                        "check standby-control","stop standby-control"])


if __name__=="__main__":
    unittest.main()
