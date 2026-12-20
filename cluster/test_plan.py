"""离线测试只验证规划逻辑和对象结构。"""
from controller import desired
from gpu_plan import plan
import unittest

class ResourcePlan(unittest.TestCase):
    def test_hosts(self):
        from readiness import capacity
        def node(host,n):
            return dict(spec={},metadata={"labels":{"kubernetes.io/hostname":host}},status=dict(conditions=[dict(type="Ready",status="True")],allocatable={"nvidia.com/gpu":n}))
        result=capacity([node("a",2),node("a",2),node("b",1)],2)
        self.assertEqual(result,dict(hosts=2,multiHost=True,gpuHosts=1,gpuSlots=1))
        for bad in (-1,True,"2.5",None):
            with self.assertRaises(ValueError):capacity([node("a",bad)],1)
        cordoned=node("a","8")
        cordoned["spec"]["unschedulable"]=True
        self.assertEqual(capacity([cordoned,node("b","1")],2)["gpuSlots"],0)

    def test_missing_load(self):
        from controller import total_active,sample
        from unittest.mock import patch
        from subprocess import TimeoutExpired
        pod={"metadata":{"name":"sample"},"status":{"podIP":"127.0.0.1"}}
        spec={"min":1,"max":3,"target":2}
        for values in ([0],[0,None],[0,-1],[0,False],[0,0.5],[]):
            self.assertEqual(desired(spec,total_active(values,2),2,0,60),2)
        self.assertEqual(desired(spec,total_active([0,0],2),2,0,60),1)
        for field,n in (("min",0),("max",4),("target",0),("target",True)):
            with self.assertRaises(ValueError):desired({**spec,field:n},0,2,0,60)
        with patch("controller.k") as kubectl:
            for payload in ('{"active":-1}','{"active":null}','{"active":false}','{"active":1.5}','bad'):
                kubectl.return_value=payload
                self.assertIsNone(sample(pod))
            kubectl.side_effect=TimeoutExpired("kubectl",15)
            self.assertIsNone(sample(pod))

    def test_kv(self):
        from kv_capacity import capacity
        spec=dict(weights_mib=12000,workspace_mib=1800,layers=32,kv_heads=8,
          head_dim=128,element_bytes=2,context=4095,concurrency=4,tp=2,pp=1,replicas=1)
        result=capacity({"a":[8900]*2,"b":[10000]*2},**spec)
        self.assertEqual(result["required_mib_per_card"],8824)
        self.assertEqual(len(result["slots"]),2)
        with self.assertRaises(ValueError):capacity({"a":[10000]*3,"b":[10000]},**spec)
        with self.assertRaises(ValueError):capacity({"a":[8823]*4},**spec)
        with self.assertRaises(ValueError):capacity({"a":[9000]*4},**dict(spec,kv_heads=7))

    def test_capacity(self):
        for engine in ("vllm","sglang"):
            args=(engine,"test/image@sha256:"+"a"*64,"weights","b"*64,2,1,2)
            with self.assertRaises(ValueError):
                plan(*args,5,"test","gpu")
            group=plan(*args,6,"test","gpu")
            pod=group["items"][0]["spec"]["template"]["spec"]
            self.assertEqual(pod["containers"][0]["resources"]["limits"]["nvidia.com/gpu"],"2")
            self.assertTrue(pod["volumes"][0]["persistentVolumeClaim"]["readOnly"])

    def test_workers(self):
        from worker_pool import target,manifest
        self.assertEqual([target(2,2,0),target(0,2,5),target(0,2,6),target(120,1,0)],[2,2,1,12])
        image="internal/worker@sha256:"+"a"*64
        self.assertEqual(manifest(image,"https://coordinator.test")["spec"]["replicas"],2)
        for bad in ("http://site","https://u:p@site","https://site/path"):
            with self.assertRaises(ValueError):manifest(image,bad)
        with self.assertRaises(ValueError):target(None,1,0)
    def test_hysteresis(self):
        spec={"min":1,"max":3,"target":2}
        self.assertEqual(desired(spec,100,1,0,9),3)
        self.assertEqual(desired(spec,0,3,10,11),3)
        self.assertEqual(desired(spec,None,2,0,60),2)
        self.assertEqual(desired(spec,1,2,0,60),2)
        self.assertEqual(desired(spec,0,2,0,60),1)
if __name__=="__main__":unittest.main()
