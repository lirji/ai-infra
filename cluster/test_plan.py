"""离线测试只验证规划逻辑和对象结构。"""
from controller import desired
from gpu_plan import plan
import unittest

class ResourcePlan(unittest.TestCase):
    def test_capacity(self):
        for engine in ("vllm","sglang"):
            args=(engine,"test/image@sha256:"+"a"*64,"weights","b"*64,2,1,2)
            with self.assertRaises(ValueError):
                plan(*args,5,"test","gpu")
            group=plan(*args,6,"test","gpu")
            pod=group["items"][0]["spec"]["template"]["spec"]
            self.assertEqual(pod["containers"][0]["resources"]["limits"]["nvidia.com/gpu"],"2")
            self.assertTrue(pod["volumes"][0]["persistentVolumeClaim"]["readOnly"])

    def test_hysteresis(self):
        spec={"min":1,"max":3,"target":2}
        self.assertEqual(desired(spec,100,1,0,9),3)
        self.assertEqual(desired(spec,0,3,10,11),3)
        self.assertEqual(desired(spec,None,2,0,60),2)
        self.assertEqual(desired(spec,1,2,0,60),2)
        self.assertEqual(desired(spec,0,2,0,60),1)
if __name__=="__main__":unittest.main()
