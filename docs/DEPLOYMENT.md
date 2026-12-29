# Deploy and operate the gateway

## Service boundary

Deploy a single non-root process with persistent local storage. The [image](../Dockerfile) installs the locked production dependencies and excludes the operator's files. The [Linux launcher](../scripts/containers.py) uses host networking, drops capabilities, runs with a read-only root filesystem and mounts state read-write. It starts in the foreground. Use a dedicated operator account. The default bind is `127.0.0.1:8446`. The container needs no Stack or Factory service for service-key authentication.

Use [the quickstart](QUICKSTART-DEVELOPER.md) to initialize an owner-only `OMEGA_ROUTER_HOME` outside the workspace. Keep provider and introspection credentials in its `private/` directory alongside `policy.json`. Set files to mode `0600` and directories to `0700`. Keep user tokens outside that mount. The separate `state/router.sqlite` database holds key digests and counters. Back it up as private data.

## External TLS

Set the following non-secret values in the launch environment or through the [configuration commands](MAKEFILE.md). Substitute paths managed by the host's certificate service. Allow only intended client networks through the host firewall.

```sh
export OMEGA_ROUTER_BIND=0.0.0.0
export OMEGA_ROUTER_PORT=8446
export TLS_CERT_FILE=/run/tls/fullchain.pem
export TLS_KEY_FILE=/run/tls/privkey.pem
.venv/bin/python -m router check --policy "$OMEGA_ROUTER_HOME/private/policy.json"
make docker-run
```

The certificate and matching key are mounted read-only. The listener refuses a missing pair outside loopback. Use a hostname covered by the chain and verify from a real client with `curl --fail https://router.example.test:8446/healthz`. Configure trusted roots in clients. The Podman launcher retains supplementary groups for external key access. For Docker, ensure the service UID can read the files. Recreate the container when certificates rotate so replaced files are remounted. There is no public cleartext fallback.

## Identity setup

1. Select and back up the intended [Omega Identity](https://github.com/calvinvette/omega-identity) deployment. Run `OMEGA_LLM_ROUTER=1 make reconcile` from Identity. Keep the flag for future reconciliation.
2. Provision the generated `llm-router.secret` from beside the selected Identity settings into the gateway's private directory. Use a secured transfer and mode `0600`. Never forward it to editors.
3. Add the following top-level section to the private policy. Use the exact realm issuer and keep the other sections. Validate and restart.
4. After confirming the user's primary UUID, grant `llm-local` from the Identity account CLI. A Stack or Factory operator grant is independent. Use `omega-ai login` from a DevContainer, approve the device request, inspect `omega-ai models` and test an actual request.
5. To remove access, revoke the role and terminate sessions. Revoke outstanding service keys separately. Reconciliation without the flag leaves any previously created clients intact.

```json
{
  "identity": {
    "issuer": "https://identity.example.test:8443/realms/omega",
    "secret_file": "llm-router.secret"
  }
}
```

Identity sessions use live access-token introspection on every request. Identity outages prevent new token-authorized requests. Locally issued service keys continue to follow their own roles and expiration. The [API reference](ENDPOINTS.md) describes authorization checks.

## Local routing and memory limits

Edit [the example](../config/policy.example.json) in the private copy. Each alias must name a backend model and the native APIs it supports. Choose HTTPS or an SSH tunnel to a loopback listener. Never expose a raw model port just to reach it from a developer container.

For the example NInfer alias, start a private tunnel on the gateway host with a verified SSH host key. Keep the model server bound to the model host's loopback.

```sh
ssh -NT -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:18480:127.0.0.1:8080 model-host
```

A 35B Qwen NInfer deployment on a memory-constrained ARM64 host passed all five CLI checks using the following example settings. Supply your own executable, runtime libraries and weight path. Check the local binary's supported options before adopting the example. The profile favors one client and a small host cache. Maintain enough headroom for other workloads.

```sh
ninfer-serve "$MODEL_FILE" --model-id qwen3.6-35b-a3b \
  --host 127.0.0.1 --port 8080 --max-context 32768 --kv-capacity 32768 \
  --kv-dtype int8 --max-concurrency 1 --prefill-chunk 256 \
  --host-kv-mib 128 --host-state-slots 1 --device-state-slots 1 \
  --media-cache-mib 0 --no-cuda-graph --response-store-max-mib 8 \
  --default-max-tokens 1024 --log-stats-interval-ms 0
```

Use the local-only `ninfer` compatibility setting to omit unsupported optional reasoning fields. Configure the DevContainer with context 32768. Long reasoning responses can exhaust a small output allowance even when the input fits. The model listing advertises permitted routes independently of upstream health.

## Quotas and cloud policy

Limits apply per canonical UUID across keys, Identity sessions, providers and APIs. The router uses fixed UTC minute and day windows. Concurrency is process-local. Each admitted inference atomically reserves one request and its requested output cap before forwarding. There is no refund for a shorter completion, cancellation or provider failure. This bounds reserved output and request volume. Track input spending and actual provider invoices separately.

The `subjects` object can override any positive integer limit for a specific UUID. For example, lower a subject's daily allowance while retaining all other defaults.

```json
{
  "subjects": {
    "00000000-0000-4000-8000-000000000001": {
      "requests_per_day": 40,
      "output_tokens_per_day": 50000,
      "parallel": 1
    }
  }
}
```

Cloud access defaults off. The operator controls endpoint classification and is responsible for reviewing each HTTPS origin. Before enabling cloud routes, remove unwanted examples, select explicit models and place the corresponding credential files in `private/`. Set `cloud_enabled` to true and authorize only approved UUIDs with `llm-cloud`. That role covers **all enabled cloud aliases**. Never label a cloud endpoint as local. Review data handling, provider spend limits and egress policy before enabling any vendor. A user can reach other services outside this gateway unless you also apply network controls.

## Maintenance and rollback

Use `make docker-build smoke` for the candidate and `make docker-run` with the reviewed private settings. Use [the target guide](MAKEFILE.md) for an optional registry workflow. No production registry or unattended rollout is configured.

Before upgrades, quiesce writes and take a SQLite-aware backup or stop the process and preserve the full state directory including any WAL files. Preserve the corresponding policy, credentials and prior image digest. Check that new clients can discover expected aliases and complete a small request. Confirm a denied role and a quota response.

To roll back, stop the process, restore the previous image and matching policy and restart. Keep current accounting and revocations where compatible. If restoring an older database is necessary, review key revocations and usage since that backup before resuming access. Rotate provider files by private replacement and restart. Revoke exposed service keys by their printed ID. Avoid logging credentials, provider errors, prompts or generated text.
