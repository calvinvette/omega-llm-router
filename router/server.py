"""Small, stateless HTTP surface. User credentials never reach inference upstreams."""

import json
import logging
import sqlite3
import time
from collections import Counter
from pathlib import Path
from typing import Any

from aiohttp import (
    ClientError,
    ClientSession,
    ClientTimeout,
    DummyCookieJar,
    encode_basic_auth,
    web,
)

from .access import Actor, Store
from .policy import APIS, Limits, Model, Policy, parse_json, subject

log = logging.getLogger("omega.router")
MAX_BODY = 4 * 1024 * 1024
MAX_RESULT = 32 * 1024 * 1024
DEFAULT_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def error(code: int, message: str, wait: int = 0):
    headers = dict(DEFAULT_HEADERS)
    if wait:
        headers["Retry-After"] = str(wait)
    if code == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return web.json_response(
        {"error": {"type": "router_error", "message": message}}, status=code, headers=headers
    )


def bearer(request: web.Request) -> str:
    auth = request.headers.getall("Authorization", [])
    keys = request.headers.getall("x-api-key", [])
    if len(auth) + len(keys) != 1:
        return ""
    if keys:
        token = keys[0]
    elif auth[0].startswith("Bearer "):
        token = auth[0][7:]
    else:
        return ""
    if not token or len(token) > 16384 or any(not 33 <= ord(c) <= 126 for c in token):
        return ""
    return token


def identity(claims: dict, issuer: str) -> Actor | None:
    aud = claims.get("aud")
    if isinstance(aud, str):
        aud = [aud]
    exp = claims.get("exp")
    nbf = claims.get("nbf", 0)
    now = time.time()
    if (
        claims.get("active") is not True
        or claims.get("iss") != issuer
        or not isinstance(aud, list)
        or "omega-llm-router" not in aud
        or claims.get("azp") != "omega-llm-cli"
        or claims.get("typ") != "Bearer"
        or type(exp) is not int
        or exp <= now
        or type(nbf) is not int
        or nbf > now
    ):
        return None
    roles = claims.get("realm_access", {}).get("roles", [])
    if not isinstance(roles, list) or not all(isinstance(k, str) for k in roles):
        return None
    return Actor(subject(claims["sub"]), frozenset(roles))


def check_input(obj: Any, depth=0):
    """Deny cross-request provider state and hosted resources on a shared provider key."""
    if depth > 48:
        raise ValueError("nested request")
    if isinstance(obj, list):
        for item in obj:
            check_input(item, depth + 1)
    if isinstance(obj, dict):
        forbidden = {"file_id", "vector_store_ids", "container_id", "assistant_id", "thread_id"}
        if forbidden & obj.keys() or obj.get("type") in (
            "item_reference",
            "file",
            "input_file",
            "computer_call",
        ):
            raise ValueError("provider reference")
        for item in obj.values():
            check_input(item, depth + 1)


def ninfer_options(body: dict, api: str):
    """NInfer provides no encrypted Responses state or configurable reasoning effort."""
    if api == "responses" and "include" in body:
        if not isinstance(body["include"], list):
            raise ValueError("include must be an array")
        body["include"] = [s for s in body["include"] if s != "reasoning.encrypted_content"]
        if not body["include"]:
            del body["include"]
    body.pop("reasoning_effort", None)
    for name in ("reasoning", "output_config"):
        if isinstance(body.get(name), dict):
            if name == "reasoning":
                body[name].pop("summary", None)
            body[name].pop("effort", None)
            if not body[name]:
                del body[name]


def prepare(body: dict, api: str, route: Model, limits: Limits) -> int:
    # Client-side thread IDs describe the local editor. Drop these before looking
    # for references to shared provider resources in actual conversation input.
    for key in ("client_metadata", "metadata", "prompt_cache_key", "user", "safety_identifier"):
        body.pop(key, None)
    check_input({k: v for k, v in body.items() if k != "tools"})
    if (
        "previous_response_id" in body
        or "conversation" in body
        or "prompt" in body
        or "background" in body
        or body.get("store", False) is not False
        or type(body.get("stream", False)) is not bool
        or "n" in body
        or "best_of" in body
        or "web_search_options" in body
        or "service_tier" in body
    ):
        raise ValueError("stateful or metered extras")
    tools = body.get("tools", [])
    if not isinstance(tools, list):
        raise ValueError("tools must be an array")
    allowed = {"function", "custom"} if api != "messages" else {None, "custom"}
    for tool in tools:
        if not isinstance(tool, dict):
            raise ValueError("invalid tool")
        if api == "responses" and tool.get("type") == "namespace":
            members = tool.get("tools")
            if (
                not isinstance(members, list)
                or not members
                or any(not isinstance(t, dict) or t.get("type") not in allowed for t in members)
            ):
                raise ValueError("hosted namespace tools disabled")
        elif tool.get("type") not in allowed:
            raise ValueError("hosted tools disabled")
    if api == "responses":
        body["store"] = False
    field = {
        "responses": "max_output_tokens",
        "chat/completions": "max_tokens",
        "messages": "max_tokens",
    }[api]
    if api == "chat/completions" and "max_completion_tokens" in body:
        field = "max_completion_tokens"
    if ({"max_output_tokens", "max_tokens", "max_completion_tokens"} - {field}) & body.keys():
        raise ValueError("incompatible output limits")
    cost = body.setdefault(field, limits.max_output_tokens)
    if type(cost) is not int or not 1 <= cost <= limits.max_output_tokens:
        raise ValueError("invalid output limit")
    if route.compatibility == "ninfer":
        ninfer_options(body, api)
    body["model"] = route.model
    # Reject unencodable strings and overflowed floats before allocating budget.
    json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
    return cost


def upstream_headers(route: Model, api: str, request: web.Request):
    headers = {"Accept": "text/event-stream, application/json", "Accept-Encoding": "identity"}
    if api == "messages":
        headers["anthropic-version"] = request.headers.get("anthropic-version", "2023-06-01")
        if "anthropic-beta" in request.headers:
            headers["anthropic-beta"] = request.headers["anthropic-beta"]
    if route.key:
        if api == "messages":
            headers["x-api-key"] = route.key
        else:
            headers["Authorization"] = "Bearer " + route.key
    return headers


class Gateway:
    def __init__(self, policy: Policy, path: Path):
        self.policy = policy
        self.path = path
        self.live: Counter[str] = Counter()
        self.total = 0

    async def startup(self, app):
        self.store = Store(self.path)
        async with ClientSession(
            trust_env=False,
            auto_decompress=False,
            cookie_jar=DummyCookieJar(),
            timeout=ClientTimeout(total=600, connect=10, sock_read=180),
        ) as session:
            self.session = session
            try:
                yield
            finally:
                self.store.close()

    async def authenticate(self, token: str) -> Actor | None:
        if token.startswith("omk_"):
            return self.store.lookup(token)
        issuer, secret = self.policy.issuer, self.policy.secret
        if not token or not issuer or not secret:
            return None
        async with self.session.post(
            issuer + "/protocol/openid-connect/token/introspect",
            data={"token": token},
            headers={
                "Accept-Encoding": "identity",
                "Authorization": encode_basic_auth("omega-llm-router", secret),
            },
            allow_redirects=False,
            timeout=ClientTimeout(total=8),
        ) as result:
            if result.status != 200:
                return None
            try:
                return identity(await result.json(), issuer)
            except (ValueError, TypeError, AttributeError, KeyError):
                return None

    async def dispatch(self, request: web.Request) -> web.StreamResponse:
        if request.query_string or request.headers.get("Content-Encoding"):
            return error(400, "unexpected query or encoding")
        if self.total >= 64:
            return error(429, "gateway busy", 2)
        self.total += 1
        try:
            actor = await self.authenticate(bearer(request))
            if not actor:
                return error(401, "valid router credentials required")
            return await self.request(request, actor)
        except (ClientError, TimeoutError, OSError, sqlite3.Error):
            return error(503, "gateway dependency unavailable")
        finally:
            self.total -= 1

    async def request(self, request: web.Request, actor: Actor) -> web.StreamResponse:
        policy = self.policy
        if request.path == "/v1/models":
            return web.json_response(
                {
                    "object": "list",
                    "data": [
                        {
                            "id": name,
                            "object": "model",
                            "owned_by": "omega",
                            "apis": list(m.apis),
                            "max_output_tokens": policy.overrides.get(
                                actor.user, policy.limits
                            ).max_output_tokens,
                        }
                        for name, m in policy.models.items()
                        if m.permits(actor.roles)
                    ],
                },
                headers=DEFAULT_HEADERS,
            )
        api = request.path.removeprefix("/v1/")
        if request.content_type != "application/json":
            return error(400, "JSON required")
        try:
            body = parse_json((await request.read()).decode("utf8"))
            if not isinstance(body, dict) or not isinstance(body.get("model"), str):
                raise ValueError
            name = body["model"]
            route = policy.models.get(name)
            if not route or not route.permits(actor.roles):
                return error(403, "model unavailable")
            if api not in route.apis:
                return error(400, "model does not support this API")
            limits = policy.overrides.get(actor.user, policy.limits)
            cost = prepare(body, api, route, limits)
        except (ValueError, TypeError, RecursionError, OverflowError):
            return error(400, "invalid input, hosted feature or output limit")
        if self.live[actor.user] >= limits.parallel:
            return error(429, "parallel limit reached", 2)
        wait = self.store.reserve(actor.user, limits, cost)
        if wait:
            return error(429, "budget exhausted", wait)
        self.live[actor.user] += 1
        try:
            result = await self.forward(request, body, api, route)
            log.info("model=%s api=%s status=%d reserved=%d", name, api, result.status, cost)
            return result
        finally:
            self.live[actor.user] -= 1
            if not self.live[actor.user]:
                del self.live[actor.user]

    async def forward(self, request, body, api, route):
        async with self.session.post(
            route.base_url + "/" + api,
            json=body,
            allow_redirects=False,
            headers=upstream_headers(route, api, request),
        ) as upstream:
            if upstream.status != 200:
                status = upstream.status if upstream.status in (400, 413, 422, 429) else 502
                return error(status, "upstream rejected request", 5 if status == 429 else 0)
            if (
                upstream.content_type not in ("application/json", "text/event-stream")
                or upstream.headers.get("Content-Encoding", "identity") != "identity"
            ):
                return error(502, "invalid upstream response")
            if (upstream.content_length or 0) > MAX_RESULT:
                return error(502, "upstream response too large")
            result = web.StreamResponse(
                headers={**DEFAULT_HEADERS, "Content-Type": upstream.content_type}
            )
            await result.prepare(request)
            size = 0
            try:
                async for chunk in upstream.content.iter_chunked(32768):
                    size += len(chunk)
                    if size > MAX_RESULT:
                        raise OSError("response limit")
                    await result.write(chunk)
                await result.write_eof()
            except (OSError, ClientError, TimeoutError):
                if request.transport:
                    request.transport.close()
            return result


async def health(_):
    return web.json_response({"status": "ok"}, headers=DEFAULT_HEADERS)


def create_app(policy: Policy, path: Path):
    app = web.Application(client_max_size=MAX_BODY)
    gateway = Gateway(policy, path)
    app.cleanup_ctx.append(gateway.startup)
    app.router.add_get("/healthz", health)
    app.router.add_get("/v1/models", gateway.dispatch, allow_head=False)
    for api in APIS:
        app.router.add_post("/v1/" + api, gateway.dispatch)
    return app
