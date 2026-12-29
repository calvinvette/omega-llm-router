# Omega LLM Router

A policy gateway for the Omega Platform. The [shared DevContainer](https://github.com/calvinvette/omega-devcontainer) and other clients use approved model aliases across Responses, Chat Completions and Messages. Each alias selects an explicit backend and native protocol. An unavailable local model never triggers a cloud request.

- Authenticate through Omega Identity device login or a revocable, expiring service key tied to a UUID.
- Keep provider credentials on the gateway. Enable cloud routes explicitly and require a separate `llm-cloud` grant.
- Share request, concurrency and reserved output limits across credentials for each subject. Persist daily and minute counters in SQLite.
- Run one non-root gateway on Linux. A non-loopback listener requires operator-managed TLS.

## Try it locally

```sh
make configure-setup-ci
make install quality
make dev
make docker-build smoke
```

These checks use synthetic providers and require no real credentials. Follow the [quickstart](docs/QUICKSTART-DEVELOPER.md) for a local model, [deployment guide](docs/DEPLOYMENT.md) for TLS and Identity, and [API guide](docs/ENDPOINTS.md) for client contracts.

## Scope

The gateway allows completion APIs and client-side function tools. It has no general-purpose proxy, administrative HTTP API, embedded model server, automatic fallback or distributed accounting. The router reserves the requested output ceiling. Provider costs can also depend on input size and provider-specific features.

See the [code atlas](docs/CODE_ATLAS.md), [build commands](docs/MAKEFILE.md), [testing plan](docs/TESTING_PLAN.md), [progress](PROGRESS.md), [release notes](CHANGELOG.md) and [license](LICENSE).
