# Local operations runbook

[Home](../README.md) · [简体中文](RUNBOOK.md) · [API contracts](CONTRACTS_EN.md) · [Docker replica](../deploy/docker/README_EN.md)

For a single simulated chat request, use the [standalone sandbox](../README.md#quick-start). Follow this guide when you need the console, persistent usage records or workers.

## Check both local workspaces

Run `scripts/nexus doctor` or `scripts/nexus doctor --json` when both the native and Docker stacks are configured. Exit code 1 indicates failed or missing checks. The command compares gateway readiness, policy acknowledgements, active workers, monitoring and the sole billing owner. It reads Vault status when enabled. It never unseals Vault, changes billing or calls a model. The project 2 pulse uses the existing emergency admin after checking the local Casdoor settings, or team in other modes. It uses fixed loopback addresses and rejects redirects.

Native services discard standard output and errors. On shutdown the launcher removes only legacy log files belonging to the stopped service. It refuses links, shared files and files owned by other users. The `large_log_bytes` field still flags legacy files of at least 256 MiB. Account audits, ledgers and test reports stay intact.

## Start a test workspace

Use a fresh checkout on a host with **no existing NexusAI data volumes or running stack**. Separate checkouts still share the Compose project name and fixed ports. Run commands from the repository root.

Install Git, Bash, curl, OpenSSL, JDK 21, Maven, Go 1.27.5 with a C compiler, Python 3.10+, Node.js 24 with npm and Docker with Compose v2. Install Chrome for browser checks. The initial build needs access to dependency registries.

```sh
scripts/nexus build
NEXUS_TEST_STACK=1 scripts/nexus up
scripts/nexus status
```

Plain `up` and `restart` select OpenAI. An existing `.local/openai-profile` marker conflicts with the test flag and stops startup before initialization. Never remove the marker to convert a live installation into a test stack.

The launcher creates `.local/env` with random credentials. Compose starts the databases, then the host processes start. Flyway applies the [schema migrations](../control/src/main/resources/db/migration/). Wait for `NexusAI 已就绪`.

1. Open the [console](http://127.0.0.1:19104/). Sign in as `admin` using `ADMIN_PASSWORD` from the local file. The `team` account uses `TEAM_PASSWORD` and is restricted to the validation workspace.
2. Select **研发工作区** (development). Create a project key under **访问密钥** (access keys). Save the secret when it appears and wait for **网关已同步** (gateway synchronized).
3. In **在线调试** (playground), enter the project key, select **单次** (single request) and send `hello`. Check **请求记录** (request history) or try the [HTTP examples](CONTRACTS_EN.md#send-a-request).

After code changes, rebuild and use `NEXUS_TEST_STACK=1 scripts/nexus restart` in the test workspace. Use `scripts/nexus stop` to stop the stack. Keep the volumes, credentials and pending events together.

## Service map

| Loopback port | Service |
| --- | --- |
| 19104 | Vite preview and same-origin API proxy |
| 19100 / 19101 | Management gateway / control plane |
| 19102 | Primary inference gateway and metrics |
| 19103 / 19107 / 19108 | Simulated model replicas |
| 19109 / 19120 | Secondary gateway / shared ingress in live mode |
| 19432 / 19433 | PostgreSQL 16 / pgvector database |
| 19105 / 19106 | Optional Prometheus / Grafana |
| 19115 / 19116 | Jaeger UI / OTLP HTTP receiver |

Use `NEXUS_SUBNET` or `METRICS_SUBNET` before creating conflicting Docker networks. Keep the management and database ports private.

## Connect OpenAI

Use a separate host or an isolated environment with free ports and independent storage. Supply `OPENAI_API_KEY` through the server environment. Confirm the provider account, data policy, model access and spending limits first. A daily budget of zero means unlimited. Inference, embeddings and live checks can cost money.

```sh
scripts/nexus build
scripts/nexus openai
scripts/nexus status
curl -fsS http://127.0.0.1:19120/ready
```

Expect `2` ready gateways. The [initial release](../scripts/live.py) switches the mock binding to GPT-4.1 and preserves an existing OpenAI release. Use a development project key with the shared ingress. Team project 2 cannot submit live inference. The console stays on port 19104.

- `scripts/nexus openai-probe` runs a paid, independent non-streaming and streaming probe. Rerunning it incurs new usage.
- `scripts/verify --live` exercises paid paths and temporary databases. It needs monitoring, vector calibration and Chrome. Avoid concurrent releases.
- Manual provider tests belong in a separate test installation. The OpenAI adapter requires `OPENAI_API_KEY`. Bailian requires `DASHSCOPE_API_KEY` and `BAILIAN_BASE_URL`. Review the [provider constraints](PROVIDERS.md) before publishing a binding. Return to the mock binding and wait for synchronization before restarting the test stack.

## Verify and monitor

| Command | Scope and side effects |
| --- | --- |
| `python3 scripts/sandbox.py` | Temporary gateway, authentication, throttling, streaming and recovery. |
| `scripts/ci` | Build, tests and alert rules without model credentials. Run after installing console dependencies as in the [workflow](../.github/workflows/verify.yml). |
| `scripts/nexus check` | Writes test usage and changes simulated releases. Use disposable test data only. |
| `scripts/nexus recovery` | Interrupts local services. Run alone in a test environment. |
| `scripts/nexus bench` | Simulated benchmark. Results go to `.local/bench.json`. |
| `scripts/nexus metrics` | Starts monitoring and checks targets. Stop with `scripts/nexus metrics-stop`. |

Inspect Prometheus targets and the Grafana dashboard at `/d/nexus`. Grafana uses `admin` and `GRAFANA_PASSWORD`. Docker Desktop must be able to reach host services through `host.docker.internal`. Process counters reset on restart. Use the database ledger for reconciliation.

## Troubleshoot

| Symptom | First checks |
| --- | --- |
| Login or startup fails | Run `scripts/nexus doctor` and check `/actuator/health` on 19100 and 19101. Confirm the account and workspace. |
| Gateway policy is stale | Compare policy versions and heartbeats. Restore control-plane connectivity before admitting new work. |
| Stream breaks or returns 504 | Use `X-Request-Id` to look up usage records and check the [request outcome](CONTRACTS_EN.md#resolve-an-uncertain-outcome) before retrying. |
| Workers stop or leases churn | Check coordinator storage, worker heartbeats and queue age. Reconcile unknown attempts individually. |
| Storage fails | Stop new traffic, preserve volumes and `.local/events`, then check disk space and permissions. |
| Release needs rollback | Publish the previous binding as a new revision, wait for acknowledgements and verify one request. Keep key revocations in effect. |

### Recover usage reports

Inspect `nexus_pending`, `nexus_usage_started`, `nexus_usage_isolated` and `nexus_usage_oldest_seconds`. The gateway retries pending reports after connectivity returns. Conflicts and invalid reports are isolated as `.conflict` and `.invalid`.

Stop the affected gateway and back up its event directory before manual repair. Compare the original request ID with the ledger. Restore a report to `.ready` only after resolving the cause and ruling out a conflicting record. Replay accounting events only. Never regenerate the original request to repair missing usage.
