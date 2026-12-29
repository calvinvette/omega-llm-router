# Verification plan

## Isolated checks

Use Python 3.13, uv, OpenSSL and a local Linux container engine. No provider credentials, production realm or model downloads are needed.

```sh
make configure-setup-ci
make install quality
make test-cov
make docker-build smoke
```

The [workflow](../.github/workflows/verify.yml) validates the locked environment, style, types, tests and sample policy in the image. Python coverage counts the running test process. Additional CLI processes and live services need separate checks.

- [HTTP tests](../tests/test_gateway.py) exercise actual loopback JSON and SSE requests, API restrictions, metadata and credential isolation, errors, redirects, introspection, quota windows, concurrency, restart persistence and UUID sharing. A temporary HTTPS provider requires explicit cloud enablement, the cloud role and the correct header format. No external vendor is contacted.
- [Operator tests](../tests/test_operator.py) cover exclusive key creation and file mode, expiry bounds, revocation, policy parsing and the TLS requirement.
- [Configuration tests](../tests/test_configuration.py) check initialization, comment preservation, re-entry, dry run and malformed input. The image smoke test runs with no external network.

## Three-project Identity acceptance

Check out compatible siblings `omega-identity` and `omega-devcontainer`. Use Node 26 and a rootless, native Podman engine on Linux. Run this from the router root. The temporary Node installation is separate from the project. Install Playwright's Chromium system libraries on the test host if required.

```sh
browser=$(mktemp -d)
npm install --prefix "$browser" --ignore-scripts --no-audit --no-fund playwright@1.61.1
"$browser/node_modules/.bin/playwright" install chromium
NODE_PATH="$browser/node_modules" PYTHONPATH=. .venv/bin/python -B tests/identity.py
```

Set `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` for a compatible preinstalled browser. The [acceptance runner](../tests/identity.py) accepts `--identity` and `--devcontainer` directories for separate checkouts. It starts its own digest-pinned Keycloak on a random loopback port, provisions the two router clients twice and approves the device flow using [a disposable browser](../tests/device.cjs). It checks UUID and role isolation, a forced refresh, sign-out, role removal and denial. Each run creates and removes its own container. The test uses no production settings or real social login. Delete the temporary browser package directory when finished.

## Client and live model checks

Use the DevContainer [agent test instructions](https://github.com/calvinvette/omega-devcontainer/blob/171e5f1ffa6735daf6f1fa29e41bd7956bed37ee/docs/TESTING_PLAN.md) to exercise all five CLIs with loopback protocol fixtures and this router. For live validation follow the [deployment guide](DEPLOYMENT.md), verify the peer certificate and confirm an allowed completion, an unavailable alias and a quota denial. Repeat with a full-size context and a synthetic function tool when supported.

Test rotation and rollback against private copies of the policy and database. Confirm the same UUID consumes the same budget after a restart and that revoked service keys remain invalid. Production data, real cloud billing and provider quotas are outside CI.
