"""Durable key revocation and fixed UTC budgets shared by all credentials of one user."""

import hashlib
import secrets
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .policy import ROLES, Limits, subject


@dataclass(frozen=True)
class Actor:
    user: str
    roles: frozenset[str]


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path, isolation_level=None, timeout=1)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS credentials(
              id TEXT PRIMARY KEY, digest TEXT NOT NULL UNIQUE,
              user TEXT NOT NULL, roles TEXT NOT NULL, expires INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS usage(
              user TEXT PRIMARY KEY, day INTEGER NOT NULL, daily INTEGER NOT NULL,
              minute INTEGER NOT NULL, burst INTEGER NOT NULL, tokens INTEGER NOT NULL
            );
        """)

    def issue(self, user: str, roles: list[str], ttl: int) -> tuple[str, str]:
        if not roles or set(roles) - ROLES or not 1 <= ttl <= 90 * 86400:
            raise ValueError("specify model roles and a lifetime up to 90 days")
        secret = "omk_" + secrets.token_urlsafe(40)
        kid = str(uuid4())
        self.db.execute(
            "INSERT INTO credentials VALUES (?,?,?,?,?)",
            (
                kid,
                digest(secret),
                subject(user),
                " ".join(sorted(set(roles))),
                int(time.time()) + ttl,
            ),
        )
        return kid, secret

    def revoke(self, kid: str):
        if self.db.execute("DELETE FROM credentials WHERE id=?", (subject(kid),)).rowcount != 1:
            raise ValueError("unknown key ID")

    def lookup(self, token: str) -> Actor | None:
        row = self.db.execute(
            "SELECT user,roles FROM credentials WHERE digest=? AND expires>?",
            (digest(token), int(time.time())),
        ).fetchone()
        return Actor(row[0], frozenset(row[1].split())) if row else None

    def reserve(self, user: str, limit: Limits, cost: int) -> int:
        """Reserve the requested ceiling before inference. Zero means accepted."""
        now = int(time.time())
        day, minute = now // 86400, now // 60
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute(
                "SELECT day,daily,minute,burst,tokens FROM usage WHERE user=?", (user,)
            ).fetchone()
            daily = tokens = burst = 0
            if row and row[0] == day:
                daily, tokens = row[1], row[4]
                if row[2] == minute:
                    burst = row[3]
            if daily >= limit.requests_per_day or tokens + cost > limit.output_tokens_per_day:
                return 86400 - now % 86400
            if burst >= limit.requests_per_minute:
                return 60 - now % 60
            self.db.execute(
                "INSERT OR REPLACE INTO usage VALUES (?,?,?,?,?,?)",
                (user, day, daily + 1, minute, burst + 1, tokens + cost),
            )
            self.db.execute("COMMIT")
            return 0
        finally:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")

    def close(self):
        self.db.close()
