"""Exercise the real HTTP and SQLite boundaries with synthetic, loopback origins."""

import asyncio
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from router.access import Store
from router.policy import Policy
from router.server import create_app


class Gateway(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.actor = str(uuid.uuid4())
        self.calls = []
        self.claims = {}
        self.wait = asyncio.Event()
        self.start = asyncio.Event()

        async def upstream(request):
            if request.path.endswith("/token/introspect"):
                self.assertTrue(request.headers["Authorization"].startswith("Basic "))
                self.assertEqual((await request.post())["token"], "opaque")
                return web.json_response(self.claims)
            body = await request.json()
            self.calls.append((request.path, body, request.headers))
            if body.get("input") == "wait":
                self.start.set()
                await self.wait.wait()
            if body.get("input") == "error":
                return web.Response(status=400, text="sensitive provider details")
            if body.get("input") == "redirect":
                raise web.HTTPFound("/should-never-follow")
            if body.get("stream"):
                resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
                await resp.prepare(request)
                await resp.write(b'data: {"output":"ok"}\n\n')
                await resp.write(b"data: [DONE]\n\n")
                return resp
            return web.json_response({"accepted": True}, headers={"Set-Cookie": "hidden=1"})

        origin = web.Application()
        origin.router.add_post("/{path:.*}", upstream)
        self.origin = TestServer(origin)
        await self.origin.start_server()
        self.addAsyncCleanup(self.origin.close)
        self.issuer = str(self.origin.make_url("/realms/omega"))
        self.base = str(self.origin.make_url("/v1"))
        (self.root / "router-secret").write_text("introspection-only")
        self.raw = {
            "identity": {"issuer": self.issuer, "secret_file": "router-secret"},
            "models": {
                "local": {
                    "tier": "local",
                    "base_url": self.base,
                    "model": "actual",
                    "apis": ["chat/completions", "messages", "responses"],
                },
                "restricted": {
                    "tier": "cloud",
                    "base_url": "https://vendor.invalid/v1",
                    "model": "private",
                    "apis": ["responses"],
                    "key_file": "vendor-key",
                },
            },
            "limits": {
                "requests_per_minute": 4,
                "requests_per_day": 8,
                "output_tokens_per_day": 200,
                "max_output_tokens": 50,
                "parallel": 1,
            },
        }
        self.db = self.root / "db.sqlite"
        store = Store(self.db)
        self.kid, self.secret = store.issue(self.actor, ["llm-local"], 3600)
        self.key2 = store.issue(self.actor, ["llm-local"], 3600)[1]
        self.other = store.issue(str(uuid.uuid4()), ["llm-cloud"], 3600)[1]
        store.close()
        await self.restart()

    async def restart(self):
        if getattr(self, "http", None):
            await self.http.close()
        self.http = TestClient(TestServer(create_app(Policy.parse(self.raw, self.root), self.db)))
        await self.http.start_server()
        self.addAsyncCleanup(self.http.close)

    def headers(self, key=None):
        return {"Authorization": "Bearer " + (key or self.secret)}

    async def post(self, body=None, key=None, path="responses"):
        return await self.http.post(
            "/v1/" + path, headers=self.headers(key), json=body or {"model": "local", "input": "ok"}
        )

    async def test_access_and_revocation(self):
        self.assertEqual((await self.http.get("/healthz")).status, 200)
        self.assertEqual((await self.http.get("/v1/models")).status, 401)
        res = await self.http.get("/v1/models", headers=self.headers())
        self.assertEqual([m["id"] for m in (await res.json())["data"]], ["local"])
        self.assertEqual((await self.post(key="omk_wrong")).status, 401)
        self.assertEqual((await self.post(key=self.other)).status, 403)
        self.assertEqual((await self.post({"model": "restricted"}, self.other)).status, 403)
        self.assertEqual((await self.post({"model": "invented"})).status, 403)
        store = Store(self.db)
        store.revoke(self.kid)
        store.close()
        self.assertEqual((await self.post()).status, 401)
        self.assertFalse(self.calls)

    async def test_formats_stream_and_isolation(self):
        r = await self.post()
        self.assertEqual(r.status, 200)
        self.assertNotIn("Set-Cookie", r.headers)
        self.assertEqual(self.calls[0][0], "/v1/responses")
        self.assertEqual(
            self.calls[0][1],
            {"input": "ok", "model": "actual", "max_output_tokens": 50, "store": False},
        )
        r = await self.post(
            {"model": "local", "messages": [], "stream": True}, path="chat/completions"
        )
        self.assertIn("data: [DONE]", await r.text())
        r = await self.http.post(
            "/v1/messages",
            headers={
                "x-api-key": self.secret,
                "anthropic-version": "2023-06-01",
                "Cookie": "session=private",
                "X-Other": "redact",
            },
            json={"model": "local", "max_tokens": 20, "messages": []},
        )
        self.assertEqual(r.status, 200)
        self.assertEqual(self.calls[-1][2]["anthropic-version"], "2023-06-01")
        for _, _, headers in self.calls:
            for name in ["x-api-key", "Authorization", "Cookie", "X-Other"]:
                self.assertNotIn(name, headers)
        self.assertEqual(
            (await self.http.get("/v1/unsupported", headers=self.headers())).status, 404
        )

    async def test_reservations_survive_restarts_and_multiple_keys(self):
        self.raw["limits"]["output_tokens_per_day"] = 70
        await self.restart()
        self.assertEqual((await self.post()).status, 200)
        await self.restart()
        res = await self.post(key=self.key2)
        self.assertEqual(res.status, 429)
        self.assertGreater(int(res.headers["Retry-After"]), 0)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual((await self.post({"model": "local", "max_output_tokens": 20})).status, 200)

    async def test_parallel_and_minute_limits(self):
        self.raw["limits"]["requests_per_minute"] = 2
        await self.restart()
        with patch("router.access.time.time", return_value=int(time.time()) // 60 * 60):
            f = asyncio.create_task(self.post({"model": "local", "input": "wait"}))
            try:
                await asyncio.wait_for(self.start.wait(), 2)
                self.assertEqual((await self.post(key=self.key2)).status, 429)
            finally:
                self.wait.set()
                await f
            self.assertEqual((await self.post()).status, 200)
            self.assertEqual((await self.post()).status, 429)

    async def test_invalid_or_stateful_requests_never_forward(self):
        for attrs in [
            {"max_output_tokens": True},
            {"max_tokens": 50},
            {"max_output_tokens": 51},
            {"store": True},
            {"previous_response_id": "another"},
            {"tools": [{"type": "web_search"}]},
            {"tools": [{"type": "mcp"}]},
            {"input": [{"file_id": "x"}]},
            {"stream": 1},
            {"n": 2},
        ]:
            self.assertEqual((await self.post({"model": "local", **attrs})).status, 400, attrs)
        r = await self.http.post(
            "/v1/responses", headers=self.headers(), data='{"model":"local","model":"other"}'
        )
        self.assertEqual(r.status, 400)
        self.assertFalse(self.calls)

    async def test_namespace_can_group_only_client_side_tools(self):
        def payload(kind):
            return {
                "model": "local",
                "tools": [
                    {
                        "type": "namespace",
                        "name": "local",
                        "tools": [{"type": kind, "name": "client"}],
                    }
                ],
            }

        self.assertEqual((await self.post(payload("web_search"))).status, 400)
        self.assertEqual((await self.post(payload("function"))).status, 200)
        self.assertEqual(len(self.calls), 1)

    async def test_local_thread_metadata_is_stripped_not_a_provider_reference(self):
        body = {
            "model": "local",
            "client_metadata": {"thread_id": "local-only"},
            "user": "should-not-leak",
            "prompt_cache_key": "local",
        }
        self.assertEqual((await self.post(body)).status, 200)
        for key in ("client_metadata", "prompt_cache_key", "user"):
            self.assertNotIn(key, self.calls[-1][1])

    async def test_ninfer_only_strips_unsupported_request_fields(self):
        body = {
            "model": "local",
            "include": ["reasoning.encrypted_content"],
            "reasoning": {"effort": "high", "summary": "auto"},
        }
        self.assertEqual((await self.post(body)).status, 200)
        self.assertEqual(self.calls[-1][1]["include"], body["include"])
        self.raw["models"]["local"]["compatibility"] = "ninfer"
        await self.restart()
        self.assertEqual((await self.post(body)).status, 200)
        self.assertNotIn("include", self.calls[-1][1])
        self.assertNotIn("reasoning", self.calls[-1][1])
        body = {"model": "local", "output_config": {"effort": "high", "format": "text"}}
        self.assertEqual((await self.post(body, path="messages")).status, 200)
        self.assertEqual(self.calls[-1][1]["output_config"], {"format": "text"})
        self.raw["models"]["restricted"]["compatibility"] = "ninfer"
        with self.assertRaises(ValueError):
            Policy.parse(self.raw, self.root)

    async def test_no_upstream_error_or_redirect_leak(self):
        for action in ["error", "redirect"]:
            resp = await self.post({"model": "local", "input": action})
            self.assertGreaterEqual(resp.status, 400)
            self.assertNotIn("sensitive", await resp.text())
        self.assertEqual(len(self.calls), 2)

    async def test_identity_token_must_be_active_scoped_unexpired(self):
        self.claims = {
            "iss": self.issuer,
            "active": True,
            "sub": self.actor,
            "aud": ["omega-llm-router"],
            "azp": "omega-llm-cli",
            "typ": "Bearer",
            "exp": 4102444800,
            "realm_access": {"roles": ["llm-local"]},
        }
        self.assertEqual((await self.post(key="opaque")).status, 200)
        for attr, value in [
            ("active", False),
            ("iss", "wrong"),
            ("aud", "omega-stack"),
            ("azp", "omega-hostui"),
            ("typ", "Refresh"),
            ("sub", "email"),
            ("exp", 1),
            ("realm_access", {"roles": ["stack-operator"]}),
        ]:
            with patch.dict(self.claims, {attr: value}):
                self.assertIn((await self.post(key="opaque")).status, (401, 403), attr)
        self.assertEqual(len(self.calls), 1)

    async def test_prevent_cleartext_cloud_and_unsafe_config(self):
        for addr in [
            "http://remote.test/v1",
            "https://invalid-user@remote.test/v1",
            "https://example.org/v1?a=token",
        ]:
            self.raw["models"]["restricted"]["base_url"] = addr
            with self.assertRaises(ValueError):
                Policy.parse(self.raw, self.root)

    async def test_cloud_requires_role_switch_and_private_credential(self):
        import ssl
        import subprocess

        from aiohttp import ClientSession, TCPConnector

        from router.__main__ import tls

        # A short-lived local certificate avoids sending a prompt or a secret off-host.
        cert = self.root / "fixture.pem"
        key = self.root / "fixture.key"
        await asyncio.to_thread(
            subprocess.run,
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=fixture.test",
                "-addext",
                "subjectAltName=IP:127.0.0.1",
                "-keyout",
                str(key),
                "-out",
                str(cert),
            ],
            check=True,
            capture_output=True,
        )
        server = web.Application()

        async def record(request):
            self.calls.append((request.path, await request.json(), request.headers))
            return web.json_response({"response": "cloud fixture"})

        server.router.add_post("/{path:.*}", record)
        fixture = TestServer(server)
        await fixture.start_server(ssl=tls("127.0.0.1", str(cert), str(key)))
        self.addAsyncCleanup(fixture.close)
        self.raw["models"]["restricted"].update(
            base_url=str(fixture.make_url("/v1")), apis=["responses", "messages"]
        )
        body = {"model": "restricted", "input": "synthetic"}
        self.assertEqual((await self.post(body, self.other)).status, 403)
        self.raw["cloud_enabled"] = True
        with self.assertRaises(FileNotFoundError):
            Policy.parse(self.raw, self.root)
        (self.root / "vendor-key").write_text("test-provider-value")
        trust = ssl.create_default_context(cafile=str(cert))

        def trusted_session(**kw):
            return ClientSession(connector=TCPConnector(ssl=trust), **kw)

        with patch("router.server.ClientSession", side_effect=trusted_session):
            await self.restart()
        self.assertEqual((await self.post(body)).status, 403)
        self.assertFalse(self.calls)
        self.assertEqual((await self.post(body, self.other)).status, 200)
        _, data, headers = self.calls[-1]
        self.assertEqual(headers["Authorization"], "Bearer test-provider-value")
        self.assertNotIn("x-api-key", headers)
        self.assertEqual(data["model"], "private")
        self.assertEqual(
            (
                await self.post({"model": "restricted", "messages": []}, self.other, "messages")
            ).status,
            200,
        )
        headers = self.calls[-1][2]
        self.assertEqual(headers["x-api-key"], "test-provider-value")
        self.assertNotIn("Authorization", headers)

    async def test_uuid_override_aggregates_keys_and_login_across_utc_day(self):
        self.raw["subjects"] = {self.actor: {"requests_per_day": 1, "max_output_tokens": 5}}
        self.claims = {
            "iss": self.issuer,
            "active": True,
            "sub": self.actor,
            "aud": "omega-llm-router",
            "azp": "omega-llm-cli",
            "typ": "Bearer",
            "exp": 4102444800,
            "realm_access": {"roles": ["llm-local"]},
        }
        await self.restart()
        day = int(time.time()) // 86400 * 86400
        with patch("router.access.time.time", return_value=day):
            self.assertEqual((await self.post(key="opaque")).status, 200)
            self.assertEqual(self.calls[-1][1]["max_output_tokens"], 5)
            self.assertEqual((await self.post(key=self.key2)).status, 429)
        # Obtain a fresh token after the service credentials have expired.
        with patch("router.access.time.time", return_value=day + 86400 * 2):
            self.assertEqual((await self.post()).status, 401)
            self.assertEqual((await self.post(key="opaque")).status, 200)

    async def test_ambiguous_auth_and_bad_payloads(self):
        for headers in [
            [("Authorization", "Bearer " + self.secret), ("x-api-key", self.key2)],
            [("Authorization", "Bearer " + self.secret), ("Authorization", "Bearer " + self.key2)],
            [("Authorization", "Basic unwanted")],
        ]:
            r = await self.http.get("/v1/models", headers=headers)
            self.assertEqual(r.status, 401)
        for data in [
            b'{"model":"local","input":1e400}',
            b'{"model":"local","model":"restricted"}',
            b"null",
            b"\xff",
        ]:
            r = await self.http.post(
                "/v1/responses",
                data=data,
                headers=self.headers() | {"Content-Type": "application/json"},
            )
            self.assertEqual(r.status, 400)
        self.assertFalse(self.calls)
