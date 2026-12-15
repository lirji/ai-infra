"""验证离线接入计划。测试数据仅用于结构检查，不能用于登录。"""
import json,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from identity_plan import preview,validate
plan=json.loads(Path("docs/identity/plan.example.json").read_text())
issuer=plan["issuer"]
metadata=dict(issuer=issuer,authorization_endpoint=issuer+"/authorize",token_endpoint=issuer+"/token",
              jwks_uri=issuer+"/keys",response_types_supported=["code"],
              code_challenge_methods_supported=["S256"],scopes_supported=["openid"])

class IdentityPlan(unittest.TestCase):
    def test_mappings(self):
        groups=validate(plan,metadata)
        self.assertEqual(preview(groups,["other","nexus-readers"]),"viewer")
        for membership in ([],["admin"],["nexus-team","nexus-finance"],"nexus-team"):
            with self.assertRaises(ValueError):preview(groups,membership)

    def test_denied(self):
        for change in (dict(audience=plan["client_id"]),dict(client_secret="invalid"),dict(redirect_uri="https://other.invalid/"),
                       dict(bindings=plan["bindings"]*2),dict(bindings=[dict(group="ops",role="admin",project=1)])):
            with self.assertRaises(ValueError):validate({**plan,**change},metadata)
        for change in (dict(issuer=issuer+"/"),dict(jwks_uri="https://other.invalid/keys"),
                       dict(code_challenge_methods_supported=["plain"])):
            with self.assertRaises(ValueError):validate(plan,{**metadata,**change})

if __name__=="__main__":unittest.main()
