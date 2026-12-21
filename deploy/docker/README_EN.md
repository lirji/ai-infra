# Run a local Docker replica

[Home](../../README.md) · [简体中文](README.md) · [Native runbook](../../docs/RUNBOOK_EN.md) · [API contracts](../../docs/CONTRACTS_EN.md)

Use this procedure to copy an **existing native OpenAI workspace** into a separate local Docker stack. For a new installation, start with the [native setup](../../docs/RUNBOOK_EN.md#connect-openai). The replica shares a host and network namespace. Keep its ports on loopback.

## Before copying data

- Install the [native build tools](../../docs/RUNBOOK_EN.md#start-a-test-workspace), Docker Compose v2 and Chrome. Run commands from the repository root.
- Keep the original `.local/env` and `.local/openai-profile`. Supply `OPENAI_API_KEY` through the environment for initial setup. Choose a free `NEXUS_POD_SUBNET` before first startup if the default conflicts.
- Keep both source databases online. Pause writes, revoke active inference keys and wait for queued or running evaluations and unfinished batches to clear. Verify that both destination databases are empty.
- The two databases are copied sequentially. Writes during the copy can leave mismatched state. Protect the replica and its credentials like the original.

## Build and initialize

```sh
scripts/docker-openai build
```

Run the following **once**, only for an empty replica. The [launcher](../../scripts/docker-openai) checks for active work and existing tables. If the copy fails, inspect both destinations before deciding how to recover.

```sh
scripts/docker-openai seed
```

Start the services and inspect their status. Allow several monitoring scrapes before verification.

```sh
scripts/docker-openai up
scripts/docker-openai status
curl -fsS http://127.0.0.1:19220/ready
scripts/docker-openai verify
```

Expect two ready gateways. Verification checks runtime state, workers, monitoring and browser pages without submitting inference. Sign in with the original administrator credentials. For updates, rebuild and repeat the startup checks. Skip the seed step.

| Service | Local address |
| --- | --- |
| Primary console | <http://127.0.0.1:19104/> |
| Docker maintenance | <http://127.0.0.1:19204/?standby=1> |
| Inference base URL | `http://127.0.0.1:19220/v1` |
| Prometheus | <http://127.0.0.1:19205/> |
| Grafana | <http://127.0.0.1:19206/d/nexus> |
| Jaeger | <http://127.0.0.1:19215/> |

## Paid traffic and budget ownership

After initialization, the databases, keys, quotas and ledgers evolve independently. The native stack initially owns paid traffic. A standby can be healthy and return `503 budget_owner_inactive` for inference. Embeddings and evaluations are also restricted. External tools can still spend money outside this guard.

To transfer ownership, schedule an offline window. Stop submissions on both stacks, revoke active keys, drain batches and evaluations, reconcile both ledgers and adjust the destination balance. Keep the databases online. Stop both control planes, quality processes and gateways and suspend automatic restarts.

Only after reconciliation, use `scripts/docker-openai owner docker --reconciled` and then `scripts/docker-openai up`. To reverse the transfer, repeat the same checks with `native` as the target and restart the native workspace. The [ownership command](owner.py) does not copy ledger entries. Never edit the ownership file directly.

## Stop, recover and rotate credentials

Use `scripts/docker-openai stop` to stop the replica and its credential session while preserving data. After a host restart, session exit or container replacement, run `scripts/docker-openai up` from a shell with the intended credential source.

The local session checks the in-memory key volume every 20 seconds. Protect `.local/docker-secrets`, database snapshots and volumes. If the session dies or Docker becomes unreachable, revoke compromised credentials with the provider.

For an external Vault Agent, set `NEXUS_VAULT_AGENT_FILE` to an atomically replaced single-line file owned by the current user with mode 0400 or 0600. This source takes precedence over the environment key. Choose either the external agent or [local Vault](../vault/README.md). After changing sources, run the startup checks again.

## Operational checks

| Task | Procedure |
| --- | --- |
| Check deployed files | `scripts/docker-openai verify-release --json` checks local Docker Desktop, workers, both site manifests, running processes, mounted packages and logging. Index changes with identical platform content appear under `same_platform`. Run the functional checks separately. |
| Exercise the management edge | After a Maven build, run `python3 tests/edge_capacity.py --proxy --burst` with the local Java, jobs, PostgreSQL and proxy images. The isolated network has two controllers and two proxies. It exercises login and report reads, removes one controller and one proxy, and repeats the checks. |
| Observe the standby | `python3 scripts/soak.py --docker` samples readiness, freshness and queues every 30 seconds for 24 hours. It generates no model load. Archive `.local/docker-soak.jsonl` before a new run. |
| Investigate a failed sample | Compare the UTC timestamp with gateway readiness, HAProxy status and Patroni logs. Preserve failures. Only use `--resume` for the same interrupted run after the process exits. |
| Inspect background jobs | Billing and evaluation use PgBouncer transaction pooling. Open the [pool dashboard](http://127.0.0.1:19206/d/nexus-job-pool) after at least two scrapes. The control plane, migrations and gateways connect directly. |
| Review gateway health | Run `bash deploy/docker/roll-gateways check` before maintenance. Check both gateways, worker visibility, policy acknowledgements and database connectivity. |
| Report availability | `python3 scripts/availability_report.py` summarizes existing one-second samples. Sampling gaps and subsecond outages limit interpretation. |

For advanced procedures, see the Chinese guides to [rolling updates](README.md#凭据轮换与滚动更新), [worker migration](../worker/README.md), [state replication](../state/README.md), [backup and recovery](../recovery/README.md) and [tracing](../observe/README.md). Each procedure has separate prerequisites. Fault drills can interrupt service.
