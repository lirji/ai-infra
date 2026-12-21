<h1 align="center">Ai-Infra · NexusAI</h1>

<p align="center">
  <strong>One chat endpoint for model rollouts, project budgets and usage tracking.</strong>
</p>

<p align="center">
  English · <a href="README_CN.md">简体中文</a>
  <br>
  <a href="#quick-start">Start</a> · <a href="#console">Console</a> · <a href="#architecture">Design</a> · <a href="#documentation">Docs</a> · <a href="#contributing">Contribute</a>
</p>

NexusAI is a multi-tenant inference gateway and web console for teams evaluating text models locally. Applications call `nexus-chat` with a project key. Operators can shift traffic to a new model, compare quality and cost, then roll back without changing client code.

- **Control spending.** Set project quotas and daily budgets, then [reconcile usage](docs/OPERATING_LOOP.md) against provider bills.
- **Evaluate a rollout.** [Split traffic](docs/ROLLOUTS.md) between two models and check [quality scores](docs/ROUTE_QUALITY.md) before shifting more requests.
- **Handle repeated or queued work.** Enable [semantic caching or batch jobs](docs/INFERENCE.md) and check individual results after interruptions.

The [HTTP API](docs/openapi.yaml) implements a subset of OpenAI-style text chat, including streaming. The [Kubernetes lab](docs/FLEET.md) runs separately. Local redundancy does not protect against host failure.

The [business integration guide (Chinese)](docs/BUSINESS_INTEGRATION.md) walks through a warehouse assistant pilot, model compatibility, and ways to measure quality and cost.

## Quick start

**Try the gateway without a provider account.** Install Git, [Go 1.27.5](gateway/go.mod), Python 3.10+ and curl. Run these commands in a Unix shell. The [sandbox](scripts/sandbox.py) sets `GOPROXY=off` during compilation, so download the Go modules first.

```sh
git clone https://github.com/lirji/ai-infra.git
cd ai-infra
(cd gateway && go mod download)
python3 scripts/sandbox.py --serve
```

Keep this terminal open. Copy the **URL only** from the first line, including `/v1/chat/completions`. In a second terminal, run the block below and paste the URL at the prompt. The port changes on each run.

```sh
(
  printf 'Sandbox URL: '
  read -r url
  curl -fsS "$url" \
    -H 'Authorization: Bearer test' \
    -H 'Content-Type: application/json' \
    -d '{"model":"nexus-chat","messages":[{"role":"user","content":"hello"}],"max_tokens":16,"stream":false}'
)
```

Look for `NexusAI 模拟引擎` in `choices[0].message.content`. Set `stream` to `true` to see server-sent events ending in `data: [DONE]`. The fixed token `test` only works in this sandbox. Press Enter in the first terminal to stop it, or wait five minutes.

## Console

![NexusAI playground with streaming, single and batch request modes](docs/assets/playground.png)

The console UI is in Chinese. This capture shows the OpenAI profile. The local test stack below uses a simulated model.

<details>
<summary>Preview GPU memory planning</summary>

![KV cache memory estimates by context length and parallelism](docs/assets/kv-cache.png)

These are estimates from the input parameters, not hardware measurements.

</details>

### Run the local test stack

Use a fresh checkout on a machine with no other NexusAI stack or existing NexusAI data volumes. Checkouts share fixed ports and the `nexusai` Compose project. In addition to the sandbox tools, install JDK 21, Maven, a C compiler for Go race tests, Node.js 24 with npm, Bash, OpenSSL and Docker with Compose v2.

> **Keep the prefix on the startup command.** Plain `scripts/nexus up` selects OpenAI. A checkout with `.local/openai-profile` stays in live mode even with the test flag. Real inference and embeddings can incur charges.

```sh
scripts/nexus build
NEXUS_TEST_STACK=1 scripts/nexus up
scripts/nexus status
```

The launcher generates `.local/env`, starts [PostgreSQL and pgvector](compose.yaml) on ports 19432 and 19433, and starts the application processes on the host. Flyway applies [database migrations](control/src/main/resources/db/migration). Wait for `NexusAI 已就绪`.

1. Open the [console](http://127.0.0.1:19104/) and sign in as `admin` using `ADMIN_PASSWORD` from `.local/env`.
2. Select **研发工作区** (development), create a project key under **访问密钥** and save it securely. Wait for **网关已同步**.
3. In **在线调试** (playground), paste the project key, choose **单次** and send `hello`. Check **请求记录** for the result. API clients use `http://127.0.0.1:19102/v1` with this key.

Run `scripts/nexus stop` to stop the stack and retain data. For startup failures, inspect `.local/*.log` and the [runbook](docs/RUNBOOK_EN.md).

<details>
<summary>Connect OpenAI or create a Docker replica</summary>

In a freshly built workspace with no other NexusAI stack or existing Compose volumes, supply `OPENAI_API_KEY` through the environment. Run `scripts/nexus openai`, then `scripts/nexus status`. The [startup script](scripts/live.py) publishes GPT-4.1 on the first switch from mock. Use a project key from **研发工作区** at `http://127.0.0.1:19120/v1`. Keep the provider key on the server.

Review [billing and model selection](docs/OPENAI.md) before sending traffic. The [Docker replica](deploy/docker/README_EN.md) requires an existing live workspace and has separate data and ports.

</details>

## Architecture

```mermaid
flowchart TD
    UI["React console"] -->|Admin| Edge["Spring Cloud Gateway"]
    Edge --> Control["Spring Boot control plane"]
    UI -->|Chat| API["Go inference gateway"]
    Client["API client"] --> API
    API -->|Policy and usage| Control
    Control --> DB[("PostgreSQL 16")]
    API -->|Chat| Model["Mock or OpenAI"]
    API -.->|Vector lookup| Vector[("pgvector")]
    Workers["Batch workers"] -->|Claim jobs| API
```

The [React console](nexus-console/) proxies browser requests to local services. The [edge service](edge/) forwards admin calls to [control](control/), which owns projects, releases and the usage ledger. The [Go gateway](gateway/) checks project policy and resolves the model alias. In live mode, [ingress](gateway/ingress.go) on port 19120 routes to gateways on 19102 and 19109. They share [batch state](gateway/shared.go) in PostgreSQL. [Redis](gateway/layer.go) is optional for shared caching.

The sandbox uses the [Python mock](runtime/mock.py) and a [test control endpoint](gateway/sandbox_test.go). It skips the console, database and persistent accounting.

## Documentation

[API contracts](docs/CONTRACTS_EN.md) · [Local runbook](docs/RUNBOOK_EN.md) · [Docker deployment](deploy/docker/README_EN.md) · [Monitoring](monitor/)

Additional guides in Chinese cover [operations and recovery](docs/README.md), [deployment options](docs/README.md#部署与恢复) and [test results](docs/FLEET_RESULTS.md).

## Contributing

Run `python3 scripts/sandbox.py` for a focused gateway check. The full suite requires Python 3.10+ for `int.bit_count()`. After a full build, run [`scripts/ci`](scripts/ci) for Java, Go, Python, [console](nexus-console/) and Prometheus rule checks. [GitHub Actions](.github/workflows/verify.yml) runs the same checks on pull requests and pushes to `main`. It also supports manual runs.

The database checks start temporary PostgreSQL instances to verify authorization snapshots, concurrent quotas and request receipts. Set `NEXUS_TEST_PG_BIN` to the directory containing `initdb` and `postgres`. Local runs report a skip if no distribution is detected and no path was specified. GitHub Actions requires these checks.

Include the mode, reproduction steps and expected result in issues. For pull requests, describe the change and include test results. Remove keys, prompts and private logs before sharing.

**License** · No repository-wide license is declared. Contact the maintainers before reusing or redistributing the code.
