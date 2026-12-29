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
