"""Exercise offline operator commands without printing credentials."""

import io
import json
import sys
import tempfile
import unittest
import uuid
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from router.__main__ import main
from router.access import Store
from router.policy import Policy


class Operator(unittest.TestCase):
    def setUp(self):
        import os

        previous = os.umask(0o077)
        self.addCleanup(os.umask, previous)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.db = self.home / "state/router.sqlite"

    def command(self, *args):
        out = io.StringIO()
        with (
            patch.object(sys, "argv", ["router", "--db", str(self.db), *args]),
            redirect_stdout(out),
        ):
            main()
        return out.getvalue()

    def test_issue_exclusive_and_revoke(self):
        owner = str(uuid.uuid4())
        path = self.home / "access.token"
        args = ["issue", "--subject", owner, "--role", "llm-local", "--output", str(path)]
        message = self.command(*args)
        token = path.read_text().strip()
        self.assertTrue(token.startswith("omk_"))
        self.assertNotIn(token, message)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(token.encode(), self.db.read_bytes())
        with self.assertRaises(FileExistsError):
            self.command(*args)
        store = Store(self.db)
        self.addCleanup(store.close)
        self.assertEqual(store.lookup(token).user, owner)
        self.command("revoke", message.split()[-1])
        self.assertIsNone(store.lookup(token))
        with self.assertRaises(ValueError):
            self.command("revoke", message.split()[-1])

    def test_invalid_key_owner_lifetime_and_symlink(self):
        output = self.home / "key"
        for uid, hours in [("email", "1"), (str(uuid.uuid4()), "0"), (str(uuid.uuid4()), "2161")]:
            with self.assertRaises(ValueError):
                self.command(
                    "issue",
                    "--subject",
                    uid,
                    "--role",
                    "llm-local",
                    "--hours",
                    hours,
                    "--output",
                    str(output),
                )
            self.assertFalse(output.exists())
        dest = self.home / "missing"
        output.symlink_to(dest)
        with self.assertRaises(FileExistsError):
            self.command(
                "issue",
                "--subject",
                str(uuid.uuid4()),
                "--role",
                "llm-local",
                "--output",
                str(output),
            )
        self.assertFalse(dest.exists())

    @patch.dict(
        "os.environ", {"OMEGA_ROUTER_BIND": "127.0.0.1", "TLS_CERT_FILE": "", "TLS_KEY_FILE": ""}
    )
    def test_check_needs_no_database_and_external_bind_requires_tls(self):
        args = ["check", "--policy", "config/policy.example.json"]
        self.assertIn("Valid policy", self.command(*args))
        self.assertFalse(self.db.exists())
        for extra in [
            ("--host", "0.0.0.0"),
            ("--port", "65536"),
            ("--port", "0"),
            ("--host", "::"),
        ]:
            with self.assertRaises(ValueError):
                self.command(*args, *extra)
        self.assertFalse(self.db.exists())

    def test_malformed_policy(self):
        original = json.loads(Path("config/policy.example.json").read_bytes())
        for change in [
            {"cloud_enabled": "false"},
            {"unknown": 1},
            {"models": {}},
            {"limits": {"requests_per_minute": 0}},
            {"subjects": {"user": {}}},
            {"identity": {"issuer": "https://example.test", "secret_file": "../bad"}},
        ]:
            with self.assertRaises(ValueError):
                Policy.parse(original | change, self.home)
