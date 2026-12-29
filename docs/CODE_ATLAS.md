# Code atlas

Omega LLM Router centralizes authorization, alias selection and bounded inference requests for local and explicitly enabled cloud backends. A single asyncio process coordinates concurrent requests. Local SQLite retains reservations and service-key state. The operator selects the deployment policy. The client cannot supply an upstream URL.

## Repository map

| Path | Responsibility |
| --- | --- |
| [Operator entry point](../router/__main__.py) | CLI parsing, TLS setup, configuration check, service-key issuance, revocation and HTTP startup |
| [Policy](../router/policy.py) and [example](../config/policy.example.json) | Parse endpoints, aliases, allowed APIs, private credentials, tiers and per-subject limits |
| [Access](../router/access.py) | Resolve key digests, store canonical user UUIDs and atomically reserve fixed-window budgets |
| [HTTP gateway](../router/server.py) | Authenticate, validate, enforce limits, adapt NInfer options and relay bounded JSON or SSE |
| [Deployment](../scripts/containers.py) and [image](../Dockerfile) | Launch the read-only unprivileged gateway with operator-managed TLS |
| [Local settings](../scripts/settings.py) | Validate the non-secret build and deployment manifest |
| [Acceptance runner](../tests/identity.py) | Verify the shared identity and client contracts in a fresh realm |

## Runtime

The gateway validates the credential before resolving the selected alias. A service key is local to the deployment. For an interactive token the gateway authenticates to the issuer's introspection endpoint. Only the returned UUID and model grants authorize requests. The model and native API must agree with policy. The gateway reserves the requested output ceiling before sending a prompt. It releases the in-flight slot when forwarding ends. No prompt, response or plaintext service key is stored in SQLite.

### Trust boundaries

![Trust boundaries](diagrams/architecture.png)

[Mermaid source for trust boundaries](diagrams/architecture.mmd)

### Router modules

![Router modules](diagrams/modules.png)

[Mermaid source for router modules](diagrams/modules.mmd)

### Authorization and discovery

![Authorization and discovery](diagrams/discovery.png)

[Mermaid source for authorization and discovery](diagrams/discovery.mmd)

### Inference and reservations

![Inference and reservations](diagrams/inference.png)

[Mermaid source for inference and reservations](diagrams/inference.mmd)

### Service key lifecycle

![Service key lifecycle](diagrams/keys.png)

[Mermaid source for service key lifecycle](diagrams/keys.mmd)

## Development

Start with the [quickstart](QUICKSTART-DEVELOPER.md). Run `make install quality` and `make docker-build smoke`. Follow the [test plan](TESTING_PLAN.md) for the optional real Identity workflow. See the [API contract](ENDPOINTS.md), [deployment guide](DEPLOYMENT.md) and [target matrix](MAKEFILE.md).
