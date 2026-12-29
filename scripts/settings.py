"""Edit local, non-secret build settings without evaluating shell input."""

import argparse
import json
import os
import re
import shlex
import subprocess
import tempfile
from ipaddress import ip_address
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "config/config-manifest.json").read_bytes())
LOCAL = ROOT / ".env"
EXAMPLE = ROOT / ".env.example"


def valid(key, value):
    spec = MANIFEST[key]
    if not value:
        return not spec["required"]
    if value.lower() in {"changeme", "placeholder"} or not re.fullmatch(spec["pattern"], value):
        return False
    if key == "OMEGA_ROUTER_PORT":
        return int(value) <= 65535
    if key == "OMEGA_ROUTER_BIND" and value != "localhost":
        try:
            ip_address(value)
        except ValueError:
            return False
    return True


def parse(text):
    values: dict[str, str] = {}
    issues = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep or key not in MANIFEST or key in values:
            issues.append(f"Line {number} is malformed, duplicated or undocumented")
            continue
        values[key] = value
    return values, issues


def check(values, issues):
    for key in MANIFEST:
        if key not in values or not valid(key, values[key]):
            issues.append(f"{key} missing, empty or invalid")
    cert, keyfile = values.get("TLS_CERT_FILE"), values.get("TLS_KEY_FILE")
    if bool(cert) != bool(keyfile) or (
        values.get("OMEGA_ROUTER_BIND", "localhost") not in ("127.0.0.1", "::1", "localhost")
        and not cert
    ):
        issues.append("Configure both TLS paths for external access")
    if issues:
        raise SystemExit("\n".join(issues))


def settings():
    values = {k: os.environ.get(k, spec["default"]) for k, spec in MANIFEST.items()}
    issues = []
    if LOCAL.exists():
        saved, issues = parse(LOCAL.read_text())
        values.update({k: os.environ.get(k, v) for k, v in saved.items()})
    check(values, issues)
    return values


def render(text, values):
    result = []
    seen = set()
    for line in [*text.splitlines(), *MANIFEST]:
        if line.startswith("# Omega setting | "):
            continue
        key, sep, _ = line.partition("=")
        if key not in MANIFEST or (not sep and line not in MANIFEST):
            result.append(line)
            continue
        if key in seen:
            continue
        spec = MANIFEST[key]
        seen.add(key)
        result.extend(
            [f"# Omega setting | {spec['description']}. {spec['source']}", f"{key}={values[key]}"]
        )
    return "\n".join(result) + "\n"


def write(path, data, dry):
    if path.is_symlink():
        raise SystemExit(f"Refusing symlink at {path.name}")
    if path.exists() and data == path.read_text():
        return
    print(("Would update " if dry else "Updating ") + path.name)
    if dry:
        return
    with tempfile.NamedTemporaryFile("w", delete=False, dir=ROOT) as f:
        f.write(data)
    os.chmod(f.name, 0o600 if path == LOCAL else 0o644)
    os.replace(f.name, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "cmd", choices=["init", "edit", "status", "update"], nargs="?", default="init"
    )
    parser.add_argument("--interactive", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("-k", choices=sorted(MANIFEST))
    parser.add_argument("-v")
    args = parser.parse_args()
    if LOCAL.is_symlink():
        parser.error("Refusing .env symlink")
    text = LOCAL.read_text() if LOCAL.exists() else ""
    saved, issues = parse(text)
    defaults = {k: s["default"] for k, s in MANIFEST.items()}
    if args.cmd == "status":
        check(saved, issues)
        if not EXAMPLE.is_file() or EXAMPLE.read_text() != render("", defaults):
            parser.error("Refresh the example with init")
        print("Local settings valid")
        return
    if issues:
        parser.error("\n".join(issues))
    values = defaults | saved
    if args.cmd == "update":
        if not args.k or args.v is None or not valid(args.k, args.v):
            parser.error("Supply a valid -k KEY -v VALUE")
        values[args.k] = args.v
    elif args.k or args.v is not None:
        parser.error("Use update to change a value")
    if args.interactive:
        for key, spec in MANIFEST.items():
            value = input(f"{key} ({spec['description']}) [{values[key]}] ").strip()
            if value:
                if not valid(key, value):
                    parser.error(f"Invalid {key}")
                values[key] = value
    write(EXAMPLE, render("", defaults), args.dry_run)
    write(LOCAL, render(text, values), args.dry_run)
    if args.cmd == "edit" and not args.dry_run:
        subprocess.run([*shlex.split(os.getenv("EDITOR") or "vi"), str(LOCAL)], check=True)  # noqa: S603
    if args.dry_run:
        print("Changed keys:", ", ".join(k for k in values if saved.get(k) != values[k]) or "none")
    print("Review .env before use and run scripts/config-manager status.")


if __name__ == "__main__":
    main()
