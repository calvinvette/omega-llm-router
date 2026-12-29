"""Local operator interface. No administrative API is published."""

import argparse
import logging
import os
import ssl
import sys
from pathlib import Path

from aiohttp import web

from .access import Store
from .policy import LOOPBACK, ROLES, Policy
from .server import create_app


def tls(host: str, cert: str | None, key: str | None):
    if not (cert or key) and host in LOOPBACK:
        return None
    if not cert or not key:
        raise ValueError("TLS_CERT_FILE and TLS_KEY_FILE required for non-loopback listeners")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    return ctx


def issue(store, args):
    # Exclusive creation prevents replacing another operator's token or following a symlink.
    with args.output.open("x", encoding="ascii") as out:
        try:
            os.fchmod(out.fileno(), 0o600)
            kid, token = store.issue(args.subject, args.role, args.hours * 3600)
            try:
                out.write(token + "\n")
                out.flush()
                os.fsync(out.fileno())
            except OSError:
                store.revoke(kid)
                raise
        except (OSError, ValueError):
            args.output.unlink(missing_ok=True)
            raise
    print("Issued key", kid)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db", type=Path, default=os.getenv("OMEGA_ROUTER_DB", "state/router.sqlite")
    )
    cmd = parser.add_subparsers(dest="command", required=True)
    for name in ["serve", "check"]:
        run = cmd.add_parser(name)
        run.add_argument(
            "--policy", type=Path, default=os.getenv("OMEGA_ROUTER_POLICY", "private/policy.json")
        )
        run.add_argument("--host", default=os.getenv("OMEGA_ROUTER_BIND", "127.0.0.1"))
        run.add_argument("--port", type=int, default=os.getenv("OMEGA_ROUTER_PORT", "8446"))
        run.add_argument("--cert", default=os.getenv("TLS_CERT_FILE"))
        run.add_argument("--key", default=os.getenv("TLS_KEY_FILE"))
    grant = cmd.add_parser(
        "issue", help="create a short-lived service credential in a new 0600 file"
    )
    grant.add_argument("--subject", required=True, help="owner UUID")
    grant.add_argument("--role", action="append", required=True, choices=sorted(ROLES))
    grant.add_argument("--hours", type=int, default=24)
    grant.add_argument("--output", type=Path, required=True)
    revoke = cmd.add_parser("revoke")
    revoke.add_argument("id", help="credential ID returned at issuance")
    args = parser.parse_args()
    if args.command in ("serve", "check"):
        policy = Policy.load(args.policy)
        ctx = tls(args.host, args.cert, args.key)
        if not 1 <= args.port <= 65535:
            raise ValueError("invalid port")
        if args.command == "check":
            print(f"Valid policy with {len(policy.models)} enabled models")
            return
        args.db.parent.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
        web.run_app(
            create_app(policy, args.db),
            host=args.host,
            port=args.port,
            ssl_context=ctx,
            access_log=None,
            handler_cancellation=True,
            print=None,
        )
    else:
        args.db.parent.mkdir(parents=True, exist_ok=True)
        store = Store(args.db)
        try:
            if args.command == "issue":
                issue(store, args)
            else:
                store.revoke(args.id)
        finally:
            store.close()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        # Policy data, provider credentials and request bodies never belong in diagnostics.
        print(
            f"Router operation failed ({type(exc).__name__}). Check arguments, paths, policy and permissions.",
            file=sys.stderr,
        )
        sys.exit(2)
