"""仅从断网 Agent 容器验证预留边界。独立合成租户不产生模型请求。"""
import asyncio
import json
from uuid import uuid4

from agentscope_platform.core.config import Settings
from agentscope_platform.domain.agent import RunContext, TenantIdentity
from agentscope_platform.infrastructure.agentscope.budget_model import BudgetAuthorityClient, _ReservationDenied


async def verify():
    settings=Settings(_env_file=None)
    if not settings.token_budget_enabled or settings.token_budget_base_url!="http://127.0.0.1:8081":
        raise RuntimeError("仅允许隔离预算服务")
    client=BudgetAuthorityClient(settings)
    scope=RunContext(TenantIdentity("budget-probe-"+uuid4().hex,"fixture"),None,str(uuid4()))
    limit=500_000
    for amount in (limit+1,limit,limit,limit+1):
        try:
            held=await client.reserve(scope,amount)
        except _ReservationDenied:
            if amount==limit:
                raise
            continue
        # 验证首次释放后仍能完整预留，重复结算不会增加额度。
        await client.settle(scope,held,0)
        await client.settle(scope,held,0)
        if amount>limit:
            raise RuntimeError("超额预留未被阻止")
    print(json.dumps(dict(mode="SANDBOX",limit=limit,overLimit=429,cycles=2,actualTokens=0)))


if __name__=="__main__":
    asyncio.run(verify())
