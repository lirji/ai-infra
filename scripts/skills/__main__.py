"""同一组纯函数供本地命令和白名单 MCP stdio 调用。"""

import argparse
import asyncio
import json
import sys

from pydantic import ValidationError

from .business import Bid, Cost, Gap, Policy, Procurement, Quality
from .engineering import Capacity, Evidence, Fidelity, Permission, Trace, jaeger

TOOLS = {
    "rag-evidence-evaluation": Evidence,
    "document-fidelity": Fidelity,
    "trace-diagnosis": Trace,
    "knowledge-permission-audit": Permission,
    "capacity-benchmark": Capacity,
    "policy-conflict": Policy,
    "procurement-match": Procurement,
    "bid-response": Bid,
    "quality-trace": Quality,
    "knowledge-gaps": Gap,
    "ai-task-cost": Cost,
}
LIMIT = 2 * 1024 * 1024


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate_field")
    return obj


def execute(name, payload):
    """错误只返回已知字段路径和类别，避免校验异常带回原文。"""
    try:
        model = TOOLS[name].model_validate(payload)
        return dict(skill=name, version=1, **model.run())
    except ValidationError as exc:
        error = exc.errors(include_input=False, include_context=False)[0]
        loc = []
        for v in error["loc"]:
            if v in ("sourceMetadata", "location", "baselineMs"):
                loc.append(v)
                break
            loc.append(v if isinstance(v, int) else "*" if error["type"] == "extra_forbidden" else v)
        return dict(status="invalid", error=error["type"], path=loc)
    except (ValueError, TypeError, OverflowError, RecursionError) as exc:
        # 标准库解析错误中可能包含用户输入，只放行已知内部错误。
        reason = str(exc)
        return dict(
            status="invalid",
            error=reason
            if reason
            in {
                "duplicate_id",
                "gold_outside_scope",
                "duplicate_citation",
                "orphan_span",
                "missing_unique_root",
                "outside_parent",
                "cycle",
                "invalid_plan",
                "impossible_duration",
                "inverted_interval",
                "duplicate_point",
                "duplicate_parent",
                "unknown_parent",
                "unknown_lot",
                "ledger_mismatch",
                "missing_charge",
                "missing_annotation",
            }
            else "invalid_data",
        )


async def serve(names):
    from mcp import types
    from mcp.server import Server
    from mcp.server.stdio import stdio_server

    server = Server("ai-infra")
    allowed = {key: TOOLS[key] for key in dict.fromkeys(names)}

    @server.list_tools()
    async def catalog():
        return [
            types.Tool(
                name=k,
                description=v.__doc__,
                inputSchema=v.model_json_schema(),
                annotations=types.ToolAnnotations(readOnlyHint=True, openWorldHint=False),
            )
            for k, v in allowed.items()
        ]

    @server.call_tool(validate_input=False)
    async def invoke(name, arguments):
        # SDK 默认错误包含原始值，统一交由严格模型验证并脱敏。
        if name not in allowed:
            result = dict(status="invalid", error="not_enabled")
        elif len(dump(arguments).encode()) > LIMIT:
            result = dict(status="invalid", error="too_large")
        else:
            result = execute(name, arguments)
        return types.CallToolResult(
            isError=result["status"] == "invalid",
            structuredContent=result,
            content=[types.TextContent(type="text", text=dump(result))],
        )

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


def dump(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="action")
    commands.add_parser("list")
    commands.add_parser("jaeger").add_argument("--budget-us", type=int, required=True)
    for cmd in ("run", "schema"):
        commands.add_parser(cmd).add_argument("name", choices=TOOLS)
    commands.add_parser("serve").add_argument("names", nargs="+", choices=TOOLS)
    args = parser.parse_args()
    if args.action == "list":
        print(dump({k: v.__doc__ for k, v in TOOLS.items()}))
    elif args.action == "schema":
        print(dump(TOOLS[args.name].model_json_schema()))
    elif args.action == "serve":
        asyncio.run(serve(args.names))
    else:
        data = sys.stdin.buffer.read(LIMIT + 1)
        try:
            if len(data) > LIMIT:
                raise ValueError("oversize")
            payload = json.loads(data.decode(), object_pairs_hook=unique)
            if args.action == "jaeger":
                result = execute("trace-diagnosis", jaeger(payload, args.budget_us))
            else:
                result = execute(args.name, payload)
        except (ValueError, RecursionError, KeyError, TypeError, AttributeError, OverflowError):
            result = dict(status="invalid", error="invalid_json_or_size")
        print(dump(result))
        return {"pass": 0, "review": 1, "invalid": 2}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
