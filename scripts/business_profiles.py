"""解析三层 Compose 文件，仅使用临时绑定和本机沙箱验证七种应用配置。"""
import json
import os
import pathlib
import re
import subprocess

from sandbox import ROOT, sandbox
from business_gate import UUID
from business_ledger import read_events, reconcile
from decimal import Decimal
from mock import stats

ROLES = (
    ("conversation-service", "chat", "stream", ""),
    ("agentscope-orchestrator", "agent", "tool", ""),
    ("workflow-service", "workflow", "json", ""),
    ("knowledge-service", "knowledge_text", "sync", "app.rag.llm.model-name"),
    ("analytics-service", "analytics", "sync", ""),
    ("eval-service", "eval", "json", "app.eval.judge.model"),
    ("agent-service", "legacy", "sync", ""),
)


def profiles(folder, java, cp, env):
    agent = pathlib.Path(os.getenv("AGENTSCOPE_PROJECT", ROOT.parent / "LLM/agentscope-platform")).resolve()
    python = agent / ".venv/bin/python"
    if not python.is_file():
        raise ValueError("缺少 AgentScope 本地开发环境")
    env = dict(env, NO_PROXY="127.0.0.1,localhost", PYTHONDONTWRITEBYTECODE="1")
    journal = folder / "journal"
    journal.mkdir(mode=0o700)
    ledger = []
    with sandbox(profiles=True, receipts=ledger) as (port, _):
        url = f"http://127.0.0.1:{port}/v1"
        settings = dict(env, NEXUS_CHAT_URL=url, NEXUS_CHAT_OUTPUT="48", NEXUS_AGENT_OUTPUT="48")
        for project, (_, role, _, _) in enumerate(ROLES, 21):
            alias = {"agent": "chat-reasoning", "eval": "chat-judge"}.get(role, "chat-default")
            binding = folder / (role + ".tsv")
            binding.write_text(f"nexus-gpt-test\t{project}\ttest-{role}\t{alias}\n")
            settings["NEXUS_" + role.upper() + "_FILE"] = str(binding)
        command = ["docker", "compose", "--env-file", os.devnull, "--profile", "*"]
        for name in ("docker-compose.yml", "docker-compose.nexus.yml", "docker-compose.nexus-gpt.yml"):
            command.extend(["-f", java / "deploy" / name])
        spec = json.loads(subprocess.check_output([*command, "config", "--format", "json"],
                                                  env=settings, cwd=folder, timeout=30))
        receipts, results = set(), {}
        before = stats["calls"]
        for project, (service, role, mode, prop) in enumerate(ROLES, 21):
            config = spec["services"][service]
            secret = "nexus_" + role
            binding = settings["NEXUS_" + role.upper() + "_FILE"]
            if ([s["source"] for s in config["secrets"]] != [secret]
                    or spec["secrets"][secret]["file"] != binding):
                raise ValueError(service + " 未挂载独立测试映射")
            # 不把 Compose 中的其他环境变量带入子进程，限定所有模型连接只能指向当前沙箱。
            params = {k: str(v) for k, v in config["environment"].items()
                      if k.startswith(("PLATFORM_GATEWAY_NEXUS", "NEXUS_", "GATEWAY_MODEL",
                                       "GATEWAY_STANDBY_MODEL", "AGENT_MODEL_MAX_OUTPUT_TOKENS",
                                       "RAG_LLM_MODEL", "EVAL_JUDGE_MODEL"))}
            for key, value in params.items():
                if key.endswith("BINDINGS"):
                    if value != "/run/secrets/" + secret:
                        raise ValueError(service + " 映射路径不匹配")
                    params[key] = binding
            if role == "agent":
                params["NEXUS_EVENT_DIR"] = str(journal)
                client = [python, ROOT / "tests/business/gpt_profile.py", url, str(project)]
            else:
                params.update(PLATFORM_GATEWAY_NEXUSEVENTDIR=str(journal), PLATFORM_GATEWAY_NEXUSAPPLICATION=service)
                client = ["java", "-cp", cp, "GptProfile", java / service / "src/main/resources/application.yml",
                          str(project), mode, url, prop]
            result = subprocess.run(client, cwd=folder, env={**env, **params}, capture_output=True,
                                    text=True, timeout=45)
            ids = re.findall(r"^RECEIPT (" + UUID.pattern + r")$", result.stdout, re.MULTILINE)
            if result.returncode or len(ids) != 1 or ids[0] in receipts:
                raise RuntimeError(service + " 响应或唯一回执校验失败")
            receipts.add(ids[0])
            results[service] = dict(project=project, revision=project+100, mode=mode)
        if stats["calls"] - before != len(ROLES):
            raise ValueError("模拟上游请求数与应用数不符")
    for row in ledger:
        row["estimated_usd"] = Decimal(row["input_tokens"] * 2 + row["output_tokens"] * 8) / 1000000
    journal_rows = read_events(journal)
    if {event.get("request") for event in journal_rows} != receipts:
        raise ValueError("应用记录与独立回执不匹配")
    return dict(model="gpt-4.1", calls=len(receipts), services=results,
                settlement=reconcile(journal_rows, ledger, sandbox=True))
