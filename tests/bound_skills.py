"""绑定、撤权和输入摘要测试，不执行外部命令。"""
from unittest import TestCase, main
from agent_skills import sample
from skills.__main__ import LIMIT, dump
from skills.bound import versions, invoke, fingerprint, isolated


class Bound(TestCase):
    def test_process_boundary(self):
        code="knowledge-gaps"
        artifact=versions()[code]["artifact"]
        self.assertRaises(RuntimeError,isolated,code,"wrong",b"{}")
        self.assertEqual(isolated(code,artifact,b'{"a":1,"a":2}')["status"],"invalid")
        self.assertEqual(isolated(code,artifact,b'{}')["status"],"invalid")

    def test_business_matrix(self):
        """用真实隔离进程逐技能核对合格、差异、非法和撤权。"""
        def order(x):
            x["orders"][0].update(quantity=10,unitPrice="8")
            x["receipts"][1]["quantity"]=5
            x["invoices"][0].update(quantity=7,amount="56")
        changes={
            "rag-evidence-evaluation":lambda x:x["cases"][0].update(citations=[]),
            "document-fidelity":lambda x:x.update(parsed=x["source"]),
            "trace-diagnosis":lambda x:x.update(budgetUs=100),
            "knowledge-permission-audit":lambda x:x["probes"][1].update(observed=False),
            "capacity-benchmark":lambda x:x["rounds"][0].update(failures=1),
            "policy-conflict":lambda x:x["rules"][1].update(scope="分部"),
            "procurement-match":order,
            "bid-response":lambda x:x["responses"].append(dict(x["responses"][0],point="审计")),
            "quality-trace":lambda x:(x["lots"][1].update(shipped=False),
                                      x["defects"][0].update(disposition="verified",verification="V")),
            "knowledge-gaps":lambda x:x["tickets"][0].update(resolved=True,evidenceFound=True,escalated=False),
            "ai-task-cost":lambda x:x["tasks"][0].update(solved=False),
        }
        self.assertEqual(changes.keys(),versions().keys())
        for code,version in versions().items():
            with self.subTest(code=code):
                clean=sample(code)
                changed=sample(code)
                changes[code](changed)
                if code not in ("rag-evidence-evaluation","capacity-benchmark","procurement-match","ai-task-cost"):
                    clean,changed=changed,clean
                for payload,status in ((clean,"pass"),(changed,"review"),(dict(clean,secret="hidden_marker"),"invalid")):
                    raw=dump(payload).encode()
                    result=isolated(code,version["artifact"],raw)
                    self.assertEqual(result["status"],status,result)
                    self.assertNotIn("hidden_marker",dump(result))
                    if status=="review":
                        self.assertGreater(result["findingCount"],0)
                        if code=="procurement-match":
                            self.assertEqual(result["metrics"]["balances"],[dict(order=1,openDelivery=4,openInvoice=-1)])
                raw=dump(clean).encode()
                task=dict(project=1, app="support", subject="u", purpose="review", scope="a",
                          code=code,inputDigest=fingerprint(raw),taskRef="t")
                grant={**task,**version,"state":"APPROVED","enabled":True,"expires":100}
                grants=iter([grant,dict(grant,state="DISABLED")])
                self.assertRaises(PermissionError,invoke,task,lambda _:raw,grants.__next__,lambda:1)

    def test_runner_faults(self):
        """仅替换测试子进程入口，真实创建临时目录、关闭日志、强杀和回收。"""
        import subprocess
        import sys
        from pathlib import Path
        from unittest.mock import patch
        popen=subprocess.Popen
        roots=[]
        for command,error in (("import time; time.sleep(20)",TimeoutError),
                              ("import sys; print('hidden_marker',file=sys.stderr); bytearray(sys.maxsize)",RuntimeError),
                              ("print('x'*1048577)",RuntimeError)):
            def launch(argv,**kw):
                roots.append(Path(kw["cwd"]))
                self.assertEqual(set(kw["env"]),{"LANG"})
                return popen([sys.executable,"-I","-B","-c",command],**kw)
            with patch("skills.bound.subprocess.Popen",launch),self.assertRaises(error) as failure:
                isolated("knowledge-gaps","fixture",b"{}")
            self.assertNotIn("hidden_marker",str(failure.exception))
            self.assertFalse(roots[-1].exists())
        self.assertEqual(len(set(roots)),3)

    def test_os_boundaries(self):
        """真实加载技能运行器的系统限制，仅尝试读取自建标记、写临时文件、连接回环和创建子进程。"""
        import socket
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        code="""
import os,socket,sys
sys.path.insert(0,sys.argv[1])
from skills.worker import restrict
sock=socket.socket()
address=("127.0.0.1",int(sys.argv[2]))
restrict()
def spawn():
    if os.fork()==0:
        os._exit(0)
for probe in (lambda:open("source","rb"), lambda:open("output","wb"), lambda:sock.connect(address),spawn):
    try:
        probe()
    except PermissionError:
        continue
    os._exit(1)
os._exit(0)
"""
        with tempfile.TemporaryDirectory() as root,socket.socket() as listener:
            listener.bind(("127.0.0.1",0))
            listener.listen()
            Path(root,"source").write_text("synthetic")
            subprocess.run([sys.executable,"-I","-B","-c",code,str(Path("scripts").resolve()),
                            str(listener.getsockname()[1])],cwd=root,env={"LANG":"C.UTF-8"},
                           timeout=10,check=True)
            self.assertFalse(Path(root,"output").exists())

    def test_binding(self):
        catalog = versions()
        self.assertEqual(len(catalog), 11)
        for code, version in catalog.items():
            data = dump(sample(code)).encode()
            task = dict(project=1, app="support", subject="u", purpose="review", scope="a",
                        code=code, inputDigest=fingerprint(data), taskRef="t")
            grant = dict(task, **{k:v for k,v in version.items() if k != "code"},
                         state="APPROVED", enabled=True, expires=100)
            load = lambda limit: data[:limit]
            from skills.__main__ import execute
            self.assertEqual(invoke(task,load,lambda:grant,lambda:1),execute(code,sample(code)))
            for change in (dict(project=2), dict(scope="b"), dict(subject="x"), dict(revision=2), dict(artifact="x"),
                           dict(state="DISABLED"), dict(expires=1), dict(enabled=False)):
                self.assertRaises(PermissionError, invoke, task, lambda _:self.fail(), lambda:dict(grant, **change), lambda:1)
            for grants in ([grant, None], [grant, grant, None]):
                self.assertRaises(PermissionError, invoke, task, load, iter(grants).__next__, lambda:1)
            self.assertRaises(ValueError, invoke, task, lambda _: b"x"*(LIMIT+1), lambda:grant, lambda:1)


if __name__ == "__main__":
    main()
