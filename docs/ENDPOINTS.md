# Gateway API

[Route registration, authentication and forwarding](../router/server.py) use a fixed path allowlist. Serve externally over verified HTTPS. The only unauthenticated operation is the health probe.

| Method and path | Handler | Input and response |
| --- | --- | --- |
| `GET /healthz` | `health` | Returns `{"status":"ok"}` without contacting providers |
| `GET /v1/models` | `Gateway.request` | Returns `data` with authorized alias IDs, `apis` and `max_output_tokens`. No prompt budget consumed |
| `POST /v1/responses` | `Gateway.request` and `forward` | `model`, `input`, optional `max_output_tokens` and `stream`. The router forces `store=false` |
| `POST /v1/chat/completions` | Same | `model`, `messages` and optional `max_tokens` or `max_completion_tokens` |
| `POST /v1/messages` | Same | `model`, `messages` and optional `max_tokens`. Sends a provider API version and supported request headers |

## Authorization

Supply exactly one `Authorization: Bearer …` or `x-api-key` credential. A service key resolves to its assigned UUID and roles until revoked or expired. Identity access tokens require live introspection, the exact configured issuer, `omega-llm-cli` authorized party, `omega-llm-router` audience, bearer type, valid times and canonical UUID. ID tokens, refresh tokens and unrelated clients do not grant model access. A valid user without model grants sees an empty list.

The [policy](../router/policy.py) maps aliases to provider names and API sets. Each enabled local alias requires `llm-local`. Cloud aliases need both `cloud_enabled: true` and `llm-cloud`. A role covers its entire tier. The `subjects` map overrides numeric limits per UUID. It grants no roles.

## Request and response handling

Send UTF-8 JSON with `Content-Type: application/json` and no query or content encoding. The request size boundary is 4 MiB. Send a single completion with an integer output limit between one and the subject ceiling. An omitted limit reserves the ceiling. Server-side tools, provider file and thread references, background jobs, previous responses, multi-sample options and stored responses are restricted. The router accepts client-executed functions, supported custom tools and Responses namespaces containing only these types. It never executes a tool.

```json
{
  "model": "qwen3.6-35b-a3b",
  "input": "Return the word READY",
  "max_output_tokens": 128,
  "store": false,
  "stream": true
}
```

POST requests return the provider's JSON or server-sent events. Provider model names may appear in responses. Streaming relays chunks as received. The response limit is 32 MiB. A late failure or oversized stream closes the transport and the client should treat the partial result as incomplete. The router drops client metadata and cookies, substitutes the configured model and attaches the provider credential. Upstream requests reject redirects. A local route with `compatibility: "ninfer"` also drops unsupported encrypted reasoning inclusion, effort and reasoning summary preferences.

## Failure semantics

| Status | Meaning |
| --- | --- |
| 400, 413 or 422 | Invalid request, limit, hosted feature, size or provider rejection |
| 401 | Missing, ambiguous, expired or invalid credentials |
| 403 | Unknown or unauthorized model |
| 404 or 405 | Unsupported path or verb |
| 429 | Minute, day, concurrency or provider limit. Observe `Retry-After` |
| 502 or 503 | Unusable provider response or unavailable dependency |

Application errors use `{"error":{"type":"router_error","message":"…"}}`. HTTP parser and framework errors can return plain text. Reservations persist after upstream errors. Retrying spends another reservation.

The [operator CLI](../router/__main__.py) handles configuration checks, issuance and revocation offline. There is no endpoint to mint keys, change quotas or select an arbitrary upstream URL.
