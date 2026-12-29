#!/usr/bin/env python3
"""Run the configured engine directly with an argument list."""

import argparse
import os
import shutil
import subprocess
from pathlib import Path

from settings import ROOT, settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["build", "run", "tag", "push", "smoke"])
    action = parser.parse_args().action
    cfg = settings()
    engine, image = cfg["ENGINE"], cfg["IMAGE"]
    if not shutil.which(engine):
        parser.error("Install the selected container engine or set ENGINE=podman or ENGINE=docker")

    def call(*args):
        subprocess.run([engine, *args], cwd=ROOT, check=True)  # noqa: S603

    if action == "build":
        if not (ROOT / "Dockerfile").is_file():
            parser.error("Expected a checkout containing Dockerfile")
        call("build", "-t", image, ".")
        return
    if action in ("tag", "push"):
        remote = os.getenv("REMOTE_IMAGE", "")
        if (
            not remote
            or remote.startswith("-")
            or "/" not in remote
            or ":" not in remote.split("/")[-1]
        ):
            parser.error("Set REMOTE_IMAGE to the approved registry/repository:tag")
        if action == "push":
            call("push", remote)
        else:
            call("tag", image, remote)
        return
    userns = ["--userns=keep-id"] if engine == "podman" and os.getuid() != 0 else []
    run = ["run", "--rm", *userns]
    if action == "smoke":
        call(
            *run,
            "--network=none",
            "--read-only",
            "--cap-drop=all",
            "-v",
            f"{ROOT}/config/policy.example.json:/example.json:ro",
            image,
            "check",
            "--policy",
            "/example.json",
        )
        return
    home = Path(cfg["OMEGA_ROUTER_HOME"]).expanduser().resolve()
    if home.is_relative_to(ROOT):
        parser.error("Keep the router configuration and state outside the checkout")
    private, state = home / "private", home / "state"
    if not (private / "policy.json").is_file():
        parser.error("Install a reviewed policy.json under OMEGA_ROUTER_HOME/private")
    state.mkdir(exist_ok=True, mode=0o700)
    if any(
        p.is_symlink() or p.stat().st_mode & 0o077 or p.stat().st_uid != os.getuid()
        for p in (private, state)
    ):
        parser.error("Expected private owner-only private/ and state/ directories")
    if os.getuid() == 0:
        parser.error("Run the gateway as a dedicated unprivileged user")
    if engine == "podman" and cfg["TLS_KEY_FILE"]:
        run.append("--group-add=keep-groups")
    run.extend(
        [
            "--network=host",
            "--read-only",
            "--cap-drop=all",
            "--security-opt=no-new-privileges",
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            "-v",
            f"{private}:/private:ro",
            "-v",
            f"{state}:/state:rw",
        ]
    )
    for key in ("TLS_CERT_FILE", "TLS_KEY_FILE"):
        if path := cfg[key]:
            target = "/" + key.lower()
            source = Path(path).resolve(strict=True)
            if source.is_relative_to(ROOT) or not source.is_file():
                parser.error("Use an external certificate and key")
            run.extend(["-v", f"{source}:{target}:ro", "-e", key + "=" + target])
    call(
        *run,
        image,
        "--db",
        "/state/router.sqlite",
        "serve",
        "--policy",
        "/private/policy.json",
        "--host",
        cfg["OMEGA_ROUTER_BIND"],
        "--port",
        cfg["OMEGA_ROUTER_PORT"],
    )


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as failure:
        raise SystemExit(failure.returncode) from None
