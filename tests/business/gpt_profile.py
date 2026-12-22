"""通过 AgentScope 工厂验证工具选择，只检查返回参数，不执行工具。"""
import asyncio
import json
import sys

import httpx
from agentscope.message import ToolCallBlock, UserMsg
from agentscope_platform.core.config import Settings
from agentscope_platform.core.context import run_context
from agentscope_platform.domain.agent import RunContext, TenantIdentity
from agentscope_platform.infrastructure.agentscope.model_factory import build_openai_chat_model


async def main():
    settings = Settings(_env_file=None)
    project = int(sys.argv[2])
    if (settings.nexus_base_url != sys.argv[1] or settings.nexus_pinned_model != "gpt-4.1"
            or settings.nexus_max_output != 48 or not settings.nexus_bindings):
        raise ValueError("AgentScope 未绑定隔离网关或 GPT 型号")
    receipts = []

    async def record(response):
        response.raise_for_status()
        headers = response.headers
        if (headers["X-Nexus-Model"] != "gpt-4.1" or headers["X-Nexus-Project"] != str(project)
                or headers["X-Route-Revision"] != str(project + 100)):
            raise ValueError("AgentScope 项目或版本错误")
        receipts.append(headers["X-Request-Id"])

    tool = dict(type="function", function=dict(name="demo_lookup", description="Synthetic lookup",
                parameters=dict(type="object", properties={"id": {"type": "string"}},
                                required=["id"], additionalProperties=False)))
    async with httpx.AsyncClient(trust_env=False, event_hooks={"response": [record]}) as client:
        model = build_openai_chat_model(settings, temperature=0, stream=False,
                                        nexus_model="chat-reasoning", parallel_tool_calls=False)
        model.client_kwargs["http_client"] = client
        with run_context(RunContext(TenantIdentity("nexus-gpt-test", "synthetic"), None, "test")):
            result = await model([UserMsg(name="user", content="!tool")], tools=[tool])
        calls = [block for block in result.content if isinstance(block, ToolCallBlock)]
        if (len(receipts) != 1 or len(calls) != 1 or calls[0].name != "demo_lookup"
                or json.loads(calls[0].input) != {"id": "test-1"}):
            raise ValueError("工具调用或回执错误")
        print("RECEIPT", receipts[0])


if __name__ == "__main__":
    asyncio.run(main())
