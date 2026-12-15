import unittest
from compare_gpu import compare

class Comparison(unittest.TestCase):
    def test_compare(self):
        device=["0, test, 10, 100, 30, 1"]
        a=dict(engine="vllm",engine_version="1",before=device,after=device,artifact="a"*64,
               quality_gate=True,rps=2,dataset="test",tp=1,pp=1,parallel=2,precision="fp16",kv_bytes=2,
               raw=[dict(index=i,prefix=i%2==0,first_ms=i+1,total_ms=i+3,correct=True) for i in range(12)])
        b=dict(a,engine="sglang")
        self.assertEqual(compare(a,b)[0]["p95_ms"],14)
        for change in [dict(engine="mock"),dict(artifact="b"*64),dict(parallel=1),
                       dict(before=[]),dict(quality_gate=False),dict(after=["0, other, 10, 100, 30, 1"])]:
            with self.assertRaises(ValueError):compare(a,{**b,**change})

if __name__=="__main__":unittest.main()
