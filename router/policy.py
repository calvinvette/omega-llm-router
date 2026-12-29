"""Parse the operator's allowlist once, before opening any sockets."""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

APIS = frozenset(("responses", "chat/completions", "messages"))
ROLES = frozenset(("llm-local", "llm-cloud"))
LOOPBACK = ("localhost", "127.0.0.1", "::1")
ALIAS = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}")


def object_pairs(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("duplicate key")
    return values


def reject_constant(_):
    raise ValueError("non-finite number")


def parse_json(data):
    return json.loads(data, object_pairs_hook=object_pairs, parse_constant=reject_constant)


def subject(value: str) -> str:
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("expected canonical user UUID")
    return value


def endpoint(value: str) -> str:
    if not isinstance(value, str) or any(c.isspace() for c in value) or "\\" in value:
        raise ValueError("invalid URL")
    u = urlsplit(value)
    if (
        not u.hostname
        or u.username is not None
        or u.password is not None
        or u.query
        or u.fragment
        or u.port == 0
    ):
        raise ValueError("supply an absolute endpoint without credentials, query or fragment")
    if u.scheme != "https" and not (u.scheme == "http" and u.hostname in LOOPBACK):
        raise ValueError("use HTTPS or a loopback tunnel")
    return value.rstrip("/")


def credential(root: Path, name: str) -> str:
    if not isinstance(name, str) or not ALIAS.fullmatch(name):
        raise ValueError("credential files must be named relative to the private configuration")
    token = (root / name).read_text().strip()
    if not token or any(not 33 <= ord(c) <= 126 for c in token):
        raise ValueError("empty or invalid credential file")
    return token


@dataclass(frozen=True)
class Limits:
    requests_per_minute: int = 20
    requests_per_day: int = 300
    output_tokens_per_day: int = 250000
    max_output_tokens: int = 4096
    parallel: int = 2

    def __post_init__(self):
        if any(type(v) is not int or not 1 <= v <= 2**31 - 1 for v in vars(self).values()):
            raise ValueError("limits must be positive integers")
        if self.max_output_tokens > self.output_tokens_per_day:
            raise ValueError("the daily limit cannot be smaller than a single request")


@dataclass(frozen=True)
class Model:
    tier: str
    base_url: str
    model: str
    apis: tuple[str, ...]
    key: str | None
    compatibility: str | None = None

    def permits(self, roles) -> bool:
        return "llm-" + self.tier in roles


@dataclass(frozen=True)
class Policy:
    models: dict[str, Model]
    limits: Limits
    overrides: dict[str, Limits]
    issuer: str | None
    secret: str | None

    @classmethod
    def load(cls, path: Path):
        return cls.parse(parse_json(path.read_bytes()), path.parent)

    @classmethod
    def parse(cls, data, root: Path):
        if not isinstance(data, dict) or set(data) - {
            "identity",
            "models",
            "limits",
            "subjects",
            "cloud_enabled",
        }:
            raise ValueError("unknown policy section")
        if type(data.get("cloud_enabled", False)) is not bool:
            raise ValueError("cloud_enabled must be boolean")
        issuer = secret = None
        if ident := data.get("identity"):
            if set(ident) != {"issuer", "secret_file"}:
                raise ValueError("invalid identity settings")
            issuer = endpoint(ident["issuer"])
            secret = credential(root, ident["secret_file"])
        limits = Limits(**data.get("limits", {}))
        overrides = {
            subject(k): Limits(**(vars(limits) | v)) for k, v in data.get("subjects", {}).items()
        }
        models = {}
        for alias, entry in data["models"].items():
            if not ALIAS.fullmatch(alias) or set(entry) - {
                "tier",
                "base_url",
                "model",
                "apis",
                "key_file",
                "compatibility",
            }:
                raise ValueError("invalid model settings")
            tier = entry["tier"]
            mode = entry.get("compatibility")
            if mode is not None and (mode != "ninfer" or tier != "local"):
                raise ValueError("unsupported endpoint compatibility mode")
            url = endpoint(entry["base_url"])
            name = entry["model"]
            apis = entry["apis"]
            if tier not in ("local", "cloud") or not isinstance(name, str) or not name.strip():
                raise ValueError("invalid model or tier")
            if not isinstance(apis, list) or not apis or set(apis) - APIS:
                raise ValueError("invalid API list")
            if tier == "cloud":
                if not url.startswith("https://") or not entry.get("key_file"):
                    raise ValueError("cloud routes need TLS and a private key file")
                if not data.get("cloud_enabled", False):
                    continue
            key = credential(root, entry["key_file"]) if "key_file" in entry else None
            models[alias] = Model(tier, url, name, tuple(apis), key, mode)
        if not models:
            raise ValueError("no model routes enabled")
        return cls(models, limits, overrides, issuer, secret)
