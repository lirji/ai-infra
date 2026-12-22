"""通过 AgentScope 工厂验证工具选择，只检查返回参数，不执行工具。"""
import asyncio
import json
import sys

from pathlib import Path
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
    tool = dict(type="function", function=dict(name="demo_lookup", description="Synthetic lookup",
                parameters=dict(type="object", properties={"id": {"type": "string"}},
                                required=["id"], additionalProperties=False)))
    model = build_openai_chat_model(settings, temperature=0, stream=False,
                                    nexus_model="chat-reasoning", parallel_tool_calls=False)
    with run_context(RunContext(TenantIdentity("nexus-gpt-test", "synthetic"), None, "test")):
        result = await model([UserMsg(name="user", content="!tool")], tools=[tool])
    calls = [block for block in result.content if isinstance(block, ToolCallBlock)]
    if (len(calls) != 1 or calls[0].name != "demo_lookup"
            or json.loads(calls[0].input) != {"id": "test-1"}):
        raise ValueError("工具调用错误")
    rows = [json.loads(path.read_text()) for path in Path(settings.nexus_event_dir).glob("*.json")]
    receipt, = [row for row in rows if row["app"] == "agentscope"]
    if receipt["project"] != project or receipt["revision"] != project + 100 or receipt["model"] != "gpt-4.1":
        raise ValueError("AgentScope 项目或版本错误")
    print("RECEIPT", receipt["request"])


if __name__ == "__main__":
    asyncio.run(main())
