"""分钟采样的边界、连续性和计数守恒。"""
import sys
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,main

sys.path.insert(0,"scripts")
from task_pressure import inspect,canonical,digest


class Pressure(TestCase):
    def setUp(self):
        self.plan=dict(schema="task-pressure/1",start=0,minutes=9,nodes=["first","second"],unit="PAGE",p95LimitMs=500)
        self.rows=[dict(node=node,boot="boot1",at=i*60,sent=i*10,confirmed=i*8,replayed=i,isolated=i,pending=0,
                        p95Ms=500,freeBytes=30,totalBytes=100,errors=0) for node in self.plan["nodes"] for i in range(10)]

    def samples(self):
        return dict(schema="task-pressure-samples/1",plan=digest(self.plan),rows=self.rows)

    def report(self):
        return inspect(self.plan,self.samples())

    def test_accounting(self):
        result=self.report()
        self.assertFalse(result["issues"])
        self.assertEqual(result["totals"],dict(sent=180,confirmed=144,replayed=18,isolated=18))
        self.rows[2]["confirmed"]-=1
        self.rows[12]["confirmed"]+=1
        self.assertTrue(self.report()["freeze"])
        self.assertEqual(self.report()["changes"],[[120,"STOP_BACKGROUND"]])
        self.assertIsNone(self.report()["totals"])

    def test_capture(self):
        from task_pressure import PressureSampler
        import shutil
        disk=shutil.disk_usage(".")._replace(free=80,total=100)
        plan=dict(self.plan,minutes=3,nodes=["load"])
        meter=PressureSampler("load","first")
        samples=dict(schema="task-pressure-samples/1",plan=digest(plan),rows=[meter.sample(0,disk)])
        meter.send(501)
        meter.settle("confirmed",500,50)
        samples["rows"].append(meter.sample(60,disk))
        meter.send(2)
        meter.settle("replayed",1,100)
        meter.settle("isolated",1,125)
        samples["rows"].append(meter.sample(120,disk))
        meter.settle("confirmed",1,300)
        self.assertRaises(ValueError,meter.settle,"confirmed",1,300)
        samples["rows"].append(meter.sample(180,disk))
        report=inspect(plan,samples)
        self.assertEqual(report["totals"],dict(sent=503,confirmed=501,replayed=1,isolated=1))
        self.assertEqual([i["pendingChange"] for i in report["intervals"]],[1,0,-1])
        samples["rows"][-1]=PressureSampler("load","restart").sample(180,disk)
        self.assertIn([180,1,"NO_CONTINUITY"],inspect(plan,samples)["issues"])
        del samples["rows"][1]
        self.assertEqual(inspect(plan,samples)["validMinutes"],0)

    def test_reset(self):
        self.rows[4].update(sent=0,confirmed=0,replayed=0,isolated=0)
        self.rows[6]["boot"]="boot2"
        del self.rows[9]
        result=self.report()
        self.assertTrue(result["freeze"])
        self.assertIn([240,1,"NO_CONTINUITY"],result["issues"])
        self.assertIn([360,1,"NO_CONTINUITY"],result["issues"])
        self.assertIn([540,1,"MISSING"],result["issues"])
        self.assertEqual(result["validMinutes"],5)

    def test_backlog(self):
        for i,row in enumerate(self.rows[:10]):
            row.update(confirmed=7*i,pending=i)
        self.assertEqual(self.report()["issues"][0],[300,1,"BACKLOG"])
        self.assertEqual(self.report()["changes"],[[420,"REDUCE_IMPORT"]])

    def test_pressure(self):
        for row in self.rows[1:4]:
            row["p95Ms"]=501
        self.assertEqual(self.report()["changes"],[[180,"REDUCE_IMPORT"],[480,"NORMAL"]])
        self.rows[2]["freeBytes"]=14
        self.assertEqual(self.report()["changes"][0],[120,"STOP_BACKGROUND"])
        self.rows.pop()
        self.rows.pop(6)
        self.assertEqual(self.report()["level"],"STOP_BACKGROUND")

    def test_invalid(self):
        self.assertRaises(ValueError,inspect,dict(self.plan,unit="EVENT"),self.samples())
        self.rows[-1]=self.rows[0]
        self.assertRaises(ValueError,self.report)
        self.rows.clear()
        self.assertTrue(self.report()["freeze"])

    def test_command(self):
        with TemporaryDirectory() as root:
            paths=[Path(root)/key for key in ("plan","samples")]
            for path,data in zip(paths,(self.plan,self.samples())):
                path.write_text(canonical(data))
            for pin,status in [(digest(self.plan),0),("0"*64,2)]:
                proc=subprocess.run([sys.executable,"-B","scripts/task_pressure.py",*paths,"--pin",pin],
                                    capture_output=True,timeout=5)
                self.assertEqual(proc.returncode,status)


if __name__=="__main__":
    main()
