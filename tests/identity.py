"""Optional integration test using an isolated Keycloak and both sibling checkouts.

Run with the router environment as described in docs/TESTING_PLAN.md. No live
realm or operator settings are accepted. Credentials are scoped to this run.
"""

import argparse
import asyncio
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from aiohttp import web

from router.policy import Policy
from router.server import create_app

IMAGE = "quay.io/keycloak/keycloak@sha256:d6fa62cdbf02f731d58ecc23d26dc90d3696a7bd839d6452189ad19b454bb165"
HTTP = build_opener(ProxyHandler({}))


def local_request(url, **kwargs):
    endpoint = urlsplit(url)
    if (
        endpoint.scheme != "http"
        or endpoint.hostname != "127.0.0.1"
        or endpoint.username is not None
    ):
        raise ValueError("Only disposable loopback fixtures are allowed")
    return Request(url, **kwargs)  # noqa: S310


def read(req, optional=False):
    try:
        with HTTP.open(req, timeout=8) as response:
            data = response.read()
            return json.loads(data) if data else None
    except HTTPError as err:
        if optional and err.code == 404:
            return None
        raise


@contextmanager
def fixture(engine, root):
    def run(*args):
        return subprocess.check_output([engine, *args], text=True).strip()

    pw = secrets.token_urlsafe(32)
    env = root / "fixture.env"
    env.write_text(
        "KC_BOOTSTRAP_ADMIN_USERNAME=fixture\nKC_BOOTSTRAP_ADMIN_PASSWORD="
        + pw
        + "\nJAVA_OPTS_KC_HEAP=-Xms96m -Xmx512m\n"
    )
    extra = ["--image-volume=tmpfs"] if engine == "podman" else []
    cid = run(
        "run",
        "-d",
        *extra,
        "--env-file",
        str(env),
        "-p",
        "127.0.0.1::8080",
        IMAGE,
        "start-dev",
        "--hostname-strict=false",
        "--http-access-log-enabled=false",
    )
    try:
        binding = run("port", cid, "8080/tcp").splitlines()[0]
        assert binding.startswith("127.0.0.1:")
        origin = "http://" + binding
        master = origin + "/realms/master/protocol/openid-connect/token"
        form = urlencode(
            dict(client_id="admin-cli", grant_type="password", username="fixture", password=pw)
        )
        for _ in range(90):
            try:
                token = read(local_request(master, data=form.encode()))["access_token"]
                break
            except OSError:
                time.sleep(1)
        else:
            raise TimeoutError("disposable Keycloak did not start")
        yield origin, token
    finally:
        run("rm", "-f", "-v", cid)


def provision(origin, token):
    from deploy.admin import Admin
    from deploy.realm import configure_clients

    class API:
        ensure_client = Admin.ensure_client
        get = Admin.get

        def call(self, method, realm, resource="", payload=None, optional=False):
            path = (
                "/admin/realms"
                + ("/" + realm if realm else "")
                + ("/" + resource if resource else "")
            )
            return read(
                local_request(
                    origin + path,
                    method=method,
                    headers={
                        "Authorization": "Bearer " + token,
                        "Content-Type": "application/json",
                    },
                    data=json.dumps(payload).encode() if payload is not None else None,
                ),
                optional,
            )

    api = API()
    api.call(
        "POST",
        "",
        "",
        dict(realm="omega", enabled=True, sslRequired="none", accessTokenLifespan=120),
    )
    cfg = SimpleNamespace(
        hostui="https://app.example.test",
        factory="https://factory.example.test",
        secrets={"stack": secrets.token_urlsafe(36), "factory": secrets.token_urlsafe(36)},
    )
    configure_clients(api, cfg)
    configure_clients(api, cfg)
    password = secrets.token_urlsafe(32)
    api.call(
        "POST",
        "omega",
        "users",
        dict(
            username="tester",
            enabled=True,
            emailVerified=True,
            email="tester@example.test",
            firstName="Local",
            lastName="Tester",
            credentials=[dict(type="password", temporary=False, value=password)],
        ),
    )
    uid = api.get("omega", "users?username=tester")[0]["id"]
    role = api.get("omega", "roles/llm-local")
    path = f"users/{uid}/role-mappings/realm"
    api.call("POST", "omega", path, [role, api.get("omega", "roles/stack-operator")])
    return api, uid, password, role


def verify(client, home, issuer, gateway, api, uid, password, role):
    import base64

    env = dict(os.environ, HOME=str(home))
    args = [sys.executable, "-I", str(client), "omega-ai"]
    profile = home / ".omega/router.json"

    def login(authorized):
        with subprocess.Popen(
            [*args, "login", "--url", gateway, "--issuer", issuer, "--model", "test"],
            stderr=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env=env,
        ) as child:
            try:
                line = child.stderr.readline()
                assert line.startswith("Open "), "expected device login"
                _, verify_url, _, _, code = line.split()
                assert verify_url.startswith(issuer + "/")
                subprocess.run(
                    ["node", str(Path(__file__).with_name("device.cjs"))],
                    input=json.dumps([verify_url, code, password]),
                    text=True,
                    timeout=35,
                    check=True,
                )
                _, err = child.communicate(timeout=25)
                if authorized:
                    assert child.returncode == 0
                else:
                    assert child.returncode != 0 and "Model unavailable" in err
            finally:
                if child.poll() is None:
                    child.kill()

    login(True)
    stored = json.loads(profile.read_bytes())
    assert profile.stat().st_mode & 0o077 == 0
    claims = json.loads(base64.urlsafe_b64decode(stored["access"].split(".")[1] + "=="))
    assert claims["sub"] == uid and "llm-local" in claims["realm_access"]["roles"]
    assert "stack-operator" not in claims["realm_access"]["roles"]
    stored["expires"] = 0
    profile.write_text(json.dumps(stored))
    time.sleep(1)
    subprocess.run([*args, "models"], env=env, check=True, stdout=subprocess.DEVNULL)
    new = json.loads(profile.read_bytes())
    assert new["expires"] > time.time() + 30 and new["access"] != stored["access"]
    subprocess.run([*args, "logout"], env=env, check=True)
    assert not profile.exists()
    api.call("POST", "omega", f"users/{uid}/logout")
    try:
        read(
            local_request(
                gateway + "/v1/models", headers={"Authorization": "Bearer " + new["access"]}
            )
        )
    except HTTPError as err:
        assert err.code == 401
    else:
        raise AssertionError("ended session retained gateway access")
    api.call("DELETE", "omega", f"users/{uid}/role-mappings/realm", [role])
    login(False)
    assert not profile.exists()
    print("Device login, isolation, refresh, sign-out and role removal passed")


async def exercise(root, issuer, client, account):
    policy = Policy.parse(
        {
            "identity": {"issuer": issuer, "secret_file": "llm-router.secret"},
            "models": {
                "test": {
                    "tier": "local",
                    "base_url": "http://127.0.0.1:1/v1",
                    "model": "test",
                    "apis": ["responses"],
                }
            },
        },
        root,
    )
    runner = web.AppRunner(create_app(policy, root / "budget.db"), access_log=None)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = "http://127.0.0.1:" + str(runner.addresses[0][1])
        await asyncio.to_thread(verify, client, root, issuer, url, *account)
    finally:
        await runner.cleanup()


def main():
    if not __debug__:
        raise RuntimeError("Run without Python optimization")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--engine", choices=["docker", "podman"], default="podman")
    p.add_argument("--identity", type=Path, default=Path("../omega-identity"))
    p.add_argument("--devcontainer", type=Path, default=Path("../omega-devcontainer"))
    args = p.parse_args()
    client = (args.devcontainer / "image/config/client.py").resolve(strict=True)
    sys.path.insert(0, str(args.identity.resolve(strict=True)))
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        os.environ.update(OMEGA_LLM_ROUTER="1", OMEGA_IDENTITY_CONFIG=str(root / "settings.json"))
        with fixture(args.engine, root) as (origin, token):
            account = provision(origin, token)
            asyncio.run(exercise(root, origin + "/realms/omega", client, account))


if __name__ == "__main__":
    main()
