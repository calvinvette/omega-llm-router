import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class LocalSettings(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        root = Path(__file__).resolve().parents[1]
        for path in (
            "scripts/config-manager",
            "scripts/settings.py",
            "config/config-manifest.json",
        ):
            (self.work / path).parent.mkdir(exist_ok=True)
            shutil.copy(root / path, self.work / path)
        self.local = self.work / ".env"
        self.example = root / ".env.example"

    def manager(self, *args, ok=True):
        p = subprocess.run(
            ["./scripts/config-manager", *args],
            cwd=self.work,
            text=True,
            env=dict(os.environ, EDITOR="true"),
            input="\n" * 32,
            capture_output=True,
        )
        self.assertEqual(p.returncode == 0, ok, p.stderr)
        return p.stdout + p.stderr

    def test_repeatable_configuration(self):
        self.manager("status", ok=False)
        self.manager("--dry-run")
        self.assertFalse(self.local.exists())
        self.manager()
        self.assertEqual(self.local.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.example.read_bytes(), (self.work / ".env.example").read_bytes())
        self.local.write_text("# keep this\n" + self.local.read_text())
        self.manager("update", "-k", "ENGINE", "-v", "docker")
        old = self.local.read_bytes()
        self.assertIn(b"# keep this\n", old)
        self.assertIn(b"ENGINE=docker", old)
        self.manager("update", "-k", "ENGINE", "-v", "podman", "--dry-run")
        self.manager("init", "--interactive")
        self.manager("edit")
        self.assertEqual(old, self.local.read_bytes())
        self.manager("status")

    def test_never_executes_or_echoes_settings(self):
        self.manager()
        self.manager("update", "-k", "ENGINE", "-v", "docker\nINJECTED=bad", ok=False)
        self.local.write_text("ENGINE=$(touch error)\nUNRECOGNIZED=sentinel\n")
        self.assertNotIn("sentinel", self.manager("status", ok=False))
        self.manager("init", ok=False)
        self.assertFalse((self.work / "error").exists())
