"""无需时钟和数据库即可复验混合负载的边界。"""
import io
import unittest
from contextlib import redirect_stderr,redirect_stdout
from unittest.mock import patch

import capacity
from pressure import slo_issues


class PressureBudget(unittest.TestCase):
    def test_exact_rank(self):
        sample={"workspace":[100]*19+[900],"billing":[300]*19+[950]}
        self.assertEqual(slo_issues(500,False,0,sample),[])
        sample["workspace"][0]=100.00001
        sample["billing"].pop(0)
        issues=slo_issues(500,False,0,sample)
        self.assertEqual(len(issues),2)
        self.assertIn("workspace",issues[0])
        self.assertIn("billing",issues[1])

    def test_first_reported_separately_but_never_ignore_rejections(self):
        slow={"workspace":[101],"billing":[301]}
        self.assertFalse(slo_issues(50,True,0,slow))
        self.assertEqual(len(slo_issues(50,True,1,slow)),1)
        self.assertEqual(len(slo_issues(50,False,1,slow)),3)

    def test_optional_gate(self):
        with patch.object(capacity,"run_stage",return_value=["超标样本"]) as execute:
            capacity.main([])
            execute.assert_called_once_with(20000,[50],1,False)
            with self.assertRaisesRegex(SystemExit,"超标样本"):
                capacity.main(["--size","1000000","--check-slo"])
            execute.assert_called_with(1000000,[50,100,200,500],16,False)
            with redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
                capacity.main(["--check-slo","--rounds","1"])
            self.assertEqual(execute.call_count,2)
            execute.return_value=[]
            with redirect_stdout(io.StringIO()) as output:
                capacity.main(["--burst","--check-slo","--rounds","4","--mixed-users"])
            execute.assert_called_with(20000,[50,100,200,500],4,True)
            self.assertIn("PASS burst SLO",output.getvalue())

    def test_missing_measurement(self):
        self.assertEqual(len(slo_issues(100,False,0,{"workspace":[],"billing":[1]})),1)


if __name__=="__main__":
    unittest.main()
