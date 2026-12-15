"""固定答案格式检查，防止解析宽松导致系统性高估。"""
import unittest
from holdout import matches

class StrictAnswers(unittest.TestCase):
    def test_numeric(self):
        self.assertTrue(matches(" -4\n",-4))
        for raw in ("1.0","true","答案 1","01","1e0","NaN","1 1"):
            self.assertFalse(matches(raw,1))

    def test_json(self):
        expected={"owner":None,"paid":False}
        self.assertTrue(matches('{"paid":false,"owner":null}',expected))
        for raw in ('{"owner":null}', '{"owner":null,"paid":0}', '{"owner":null,"paid":true,"paid":false}',
                    '```json\n{"owner":null,"paid":false}\n```'):
            self.assertFalse(matches(raw,expected))
        self.assertFalse(matches('[1,1]',["01","01"]))

if __name__=="__main__":unittest.main()
