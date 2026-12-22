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

    def test_business_pool(self):
        from business_pool import prepare
        args=dict(workload="evaluation",model="vision-default",nodes={"a":[12000]*4},
                  memory=dict(weights_mib=6000,workspace_mib=1000,layers=20,kv_heads=8,head_dim=128,
                              element_bytes=2,context=4096,concurrency=3),
                  deployment=dict(engine="vllm",image="test/image@sha256:"+"a"*64,pvc="weights",
                                  model_digest="b"*64,tp=1,pp=1,quota=4,namespace="test",pool="gpu"),
                  scaling={"min":1,"max":3,"target":2},active=6,current=2,elapsed=60)
        result=prepare(**args)
        self.assertEqual(result["queue"],"batch")
        deploy=result["manifest"]["items"][0]["spec"]
        self.assertEqual(deploy["replicas"],3)
        self.assertIn("vision-default",deploy["template"]["spec"]["containers"][0]["command"])
        self.assertEqual(prepare(**dict(args,active=None))["desired"],2)
        for bad in (dict(nodes={"a":[12000]*3}),dict(model="bad"),dict(scaling={"min":1,"max":3,"target":4})):
            with self.assertRaises(ValueError):prepare(**dict(args,**bad))

    def test_pool_evidence(self):
        from pool_telemetry import advise
        args=dict(workload="indexing",model="embedding-default",
                  memory=dict(weights_mib=6000,workspace_mib=1000,layers=20,kv_heads=8,head_dim=128,
                              element_bytes=2,context=4096,concurrency=3),
                  deployment=dict(engine="vllm",image="test/image@sha256:"+"a"*64,pvc="weights",
                                  model_digest="b"*64,tp=1,pp=1,quota=4,namespace="test",pool="gpu"),
                  scaling={"min":1,"max":3,"target":2},current=2,elapsed=60)
        hosts=[dict(node="a",pool="gpu",at=99,cards=[dict(id=str(i),sku="NVIDIA-L4",free=12000) for i in range(4)])]
        worker=dict(id="a",ready=True,pool="gpu",model=args["model"],digest="b"*64,at=99,active=1,queued=0,oldest_ms=0)
        def plan_with(peer):
            return advise(args,hosts,[worker,peer],"NVIDIA-L4",200,100)
        peer=dict(worker,id="b",active=2,queued=2)
        self.assertEqual(plan_with(peer)["desired"],3)
        self.assertEqual(plan_with(peer)["decision"],"REVIEW")
        for override in (dict(at=0),dict(digest="x"),dict(ready=False),dict(pool="other"),dict(oldest_ms=201)):
            result=plan_with(dict(peer,**override))
            self.assertEqual(result["decision"],"HOLD")
            self.assertEqual(result["eligible"],["a"])
            self.assertGreaterEqual(result["desired"],2)
        hosts[0]["cards"][1]["id"]="0"
        with self.assertRaises(ValueError):plan_with(peer)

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
