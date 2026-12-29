# Developer quickstart

Use Linux, Python 3.13, uv, OpenSSL, Make and rootless Podman or Docker. The [DevContainer](../.devcontainer/devcontainer.json) supplies the language tools. Run image builds on the host. The template mounts no engine socket.

## Verify the checkout

```sh
make configure-setup-ci
make install quality
make dev
make docker-build smoke
```

These commands validate the [example policy](../config/policy.example.json) and exercise loopback fixtures. To make a real request, start a compatible backend first. The example `omega-local` uses Ollama on host loopback port 11434 and the `qwen2.5-coder:1.5b` model. Another alias targets NInfer through a tunnel. Remove routes that are absent locally.

## Prepare a private test policy

Run outside a shared account. The following commands create a fresh private profile without replacing an existing policy. Change the alias or upstream model in the private copy to match your server.

```sh
umask 077
export OMEGA_ROUTER_HOME="$HOME/.config/omega-llm-router"
mkdir -p "$OMEGA_ROUTER_HOME/private" "$OMEGA_ROUTER_HOME/state"
policy="$OMEGA_ROUTER_HOME/private/policy.json"
test -e "$policy" || cp config/policy.example.json "$policy"
${EDITOR:-vi} "$policy"
.venv/bin/python -m router check --policy "$policy"
```

Keep `cloud_enabled` false for local development. Generate a disposable subject only for this isolated test. For users in a real environment, use their verified Omega UUID and grant the minimum roles.

```sh
db="$OMEGA_ROUTER_HOME/state/router.sqlite"
subject=$(.venv/bin/python -c 'import uuid; print(uuid.uuid4())')
.venv/bin/python -m router --db "$db" issue \
  --subject "$subject" --role llm-local --hours 1 \
  --output "$OMEGA_ROUTER_HOME/test.token"
make docker-run
```

Record the printed credential ID for revocation. Start a second terminal on the same host. These commands keep authorization out of shell history and process arguments.

```sh
export OMEGA_ROUTER_HOME="$HOME/.config/omega-llm-router"
curl --fail --silent --show-error http://127.0.0.1:8446/healthz
python3 - <<'PY'
import json, os
from pathlib import Path
from urllib.request import Request, urlopen
key = (Path(os.environ["OMEGA_ROUTER_HOME"]) / "test.token").read_text().strip()
headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
origin = "http://127.0.0.1:8446/v1"
with urlopen(Request(origin + "/models", headers=headers), timeout=10) as r:
    print([m["id"] for m in json.load(r)["data"]])
payload = {"model": "omega-local", "max_tokens": 128,
           "messages": [{"role": "user", "content": "Reply with READY"}]}
request = Request(origin + "/chat/completions", json.dumps(payload).encode(), headers)
with urlopen(request, timeout=180) as r:
    print(json.load(r)["choices"][0]["message"]["content"])
PY
```

After testing, run `.venv/bin/python -m router --db "$db" revoke "$KEY_ID"` from the first shell with the recorded credential ID in `KEY_ID`. Remove the private test file. Stop the foreground gateway with Ctrl-C. For access from a development container or another host, use [HTTPS and Identity](DEPLOYMENT.md).

## Troubleshooting

- A successful `/healthz` confirms the HTTP process. A model listing confirms permissions. Test the actual inference endpoint to check the backend.
- For 401, check key expiry or the issuer, client, audience and session. For 403, check grants and the model alias. For 429, inspect `Retry-After` and the configured budgets.
- For 400, check the native API and requested output caps. For 502 or 503, check the backend, trust chain and tunnel separately. The gateway intentionally suppresses provider error details.
- For a read-only or locked database, check state ownership, local storage and the single-worker requirement. Inspect [troubleshooting and rollback](DEPLOYMENT.md) before making changes.
