# NexusAI API and data contracts

[Home](../README.md) · [简体中文](CONTRACTS.md) · [Runbook](RUNBOOK_EN.md) · [OpenAPI schema](openapi.yaml)

Use a **project key** for inference. The client sends the logical model name `nexus-chat`. A project release determines which provider and model serve the request. Keep provider credentials on the server.

## Send a request

Start the [local test stack](RUNBOOK_EN.md#start-a-test-workspace) and issue a key in the console. Set `NEXUS_PROJECT_KEY` in your shell using a secret manager. This example targets the simulated gateway. The standalone sandbox has a different port and only implements chat.

```sh
export NEXUS_API=http://127.0.0.1:19102/v1
curl -fsS "$NEXUS_API/models" \
  -H "Authorization: Bearer ${NEXUS_PROJECT_KEY:?Set a project key}"
```

The model list should include `nexus-chat`. Use a fresh operation ID for each intentional generation. Keep the ID until you know the outcome.

```sh
operation=$(openssl rand -hex 16)
curl -i "$NEXUS_API/chat/completions" \
  -H "Authorization: Bearer ${NEXUS_PROJECT_KEY:?Set a project key}" \
  -H "Idempotency-Key: $operation" \
  -H 'Content-Type: application/json' \
  -d '{"model":"nexus-chat","messages":[{"role":"user","content":"hello"}],"max_tokens":32,"stream":false}'
```

A successful response has HTTP status 200 and text in `choices[0].message.content`. Save `X-Request-Id` for lookup and `X-Trace-Id` for diagnostics. The live ingress uses `http://127.0.0.1:19120/v1`. **Live requests may incur charges.**

| Field or header | Behavior |
| --- | --- |
| `messages` | Text messages with roles `system`, `user` or `assistant`. The standard live profile allows 32 messages and 16 KiB of text in total. |
| `max_tokens` | Defaults to 128. The standard live profile accepts 1–2048. For the manual cloud smoke test, explicitly request at most 32. |
| `stream` | Set to `true` for server-sent events. Request usage with `stream_options.include_usage`. |
| `X-Nexus-Route` | Use `default` for the release policy or `auto` for route selection. Inspect `X-Route-Reason` and `X-Route-Revision`. |
| `X-Nexus-Cache` | Choose `off`, `semantic` or `vector`. Vector lookup may send text to an embedding provider and incur separate costs. |
| `X-Nexus-Context` | The `window` option keeps initial instructions, the first turn, recent turns and the current question. History must alternate user and assistant messages. |
| `X-Nexus-Prompt` | Use `active` to apply the published prompt. Check `X-Prompt-Version`. |

Parse complete SSE events across network reads. A usage-only frame can have empty choices. A complete stream ends with `data: [DONE]`. Treat a disconnect before that marker as incomplete, even if the HTTP status was 200.

## Resolve an uncertain outcome

Send the following lookup with the **original project key** and the same operation ID. If you already have a request UUID, use `GET /v1/requests/{id}`.

```sh
curl -i "$NEXUS_API/requests/by-key" \
  -H "Authorization: Bearer ${NEXUS_PROJECT_KEY:?Set a project key}" \
  -H "Idempotency-Key: ${operation:?Use the original operation ID}"
```

The response contains `request` and `outcome`. Possible outcomes are `UNCONFIRMED`, `SUCCEEDED`, `FAILED`, `CANCELLED` and `UNKNOWN`. The endpoint returns metadata only. A missing record does not prove the provider did no work.

- Chat idempotency keys use 1–128 characters matching `[a-zA-Z0-9._:-]+`. The reservation lasts at least 24 hours within the project and key scope.
- A repeated submission can return 409 with `duplicate_request` or `idempotency_conflict`. Look up the original request using `X-Original-Request-Id` when available.
- For 401, check expiry and revocation. For 429, distinguish project limits from provider throttling. After a timeout, 5xx or unknown result, reconcile usage before attempting another generation.

## Queue a batch

Use the same environment as above. Batch submission requires an idempotency key matching `[a-zA-Z0-9_-]{8,96}`. Retain the key and the exact body for recovery.

```sh
batch_operation=$(openssl rand -hex 16)
curl -i "$NEXUS_API/batches" \
  -H "Authorization: Bearer ${NEXUS_PROJECT_KEY:?Set a project key}" \
  -H "Idempotency-Key: $batch_operation" \
  -H 'Content-Type: application/json' \
  -d '{"prompts":["hello","hello again"],"max_tokens":32}'
```

Expect HTTP 202 and a batch `id`. A live batch accepts 1–16 prompts, each up to 2048 bytes. Check each item even when the batch is done.

| Method and path | Result |
| --- | --- |
| `GET /v1/batches` | Up to 16 recent summaries for this project and key. The finished count includes failures, cancellations and unknown outcomes. |
| `GET /v1/batches/{id}` | Items in input order, with state and attempt count. Another key's batch returns 404. |
| `DELETE /v1/batches/{id}` | Cancels queued and leased work. Running items continue. |

Workers assign a request ID per attempt. A crash can leave an unknown result. Inspect the usage record before resubmitting. Batch prompts and results use encrypted storage separate from the usage log.

## Administration and accounting

The native management gateway listens on port 19100. Local HTTP Basic writes require `X-Nexus: console`. Project membership determines access. The internal service routes on port 19101 use a separate service identity.

| Route under `/admin/v1/projects/{p}` | Contract |
| --- | --- |
| `GET ?page=0` | Project state, release history, policy, totals and paginated usage. |
| `POST /keys` | Supply `label` and `hours` (1–720). Store the returned `secret` immediately. Wait for the gateway to acknowledge the policy version. |
| `POST /keys/{id}/revoke` | Send an empty object. Repeated revocation is safe. |
| `POST /models` | Bind a provider and model to an immutable deployment ID. |
| `POST /revisions` | Send `deployment`, `expected`, `idem` and optionally `percent`. On 409, refresh the release before changing it. |

The gateway fetches policy snapshots and acknowledges versions. Usage events are deduplicated by request ID. Conflicting reports require investigation. Replaying a usage report must never trigger a second generation.

Cached input tokens are part of the total input. Missing usage stays unknown. Cost estimates depend on the model and price associated with the release. Reconcile them against provider invoices before settlement.

For implementation details, see the [gateway](../gateway/), [control plane](../control/) and [database migrations](../control/src/main/resources/db/migration/). The Chinese design notes also describe proposed contracts. Use the linked OpenAPI schema for the current public text API.
