"""Exercise the Rust TUI pairing service with an isolated local Worker."""
import argparse
import os
import secrets
import subprocess
import tempfile
from pathlib import Path

import httpx

from worker.wrangler_probe import local


def probe(root: Path, wrangler: Path, release: bool):
    flags = ["--manifest-path", "native/Cargo.toml", "--locked", "--bin", "agent-mail"]
    if release:
        flags.append("--release")
    subprocess.run(["cargo", "build", *flags], check=True)
    target = Path(os.environ.get("CARGO_TARGET_DIR", "native/target"))
    exe = target / ("release" if release else "debug") / ("agent-mail.exe" if os.name == "nt" else "agent-mail")
    operator = secrets.token_urlsafe(32)
    with (
        local({}, wrangler, root, portal_operator=operator) as url,
        httpx.Client(base_url=url, trust_env=False) as api,
    ):
        def manage(action, key, **body):
            headers = {"Origin": url, "Authorization": "Bearer " + key}
            res = api.post("/manage/" + action, headers=headers, json=body)
            res.raise_for_status()
            return res.json()

        owner = manage("signup", operator, username="Probe")["owner"]
        for label in ["a", "b"]:
            cmd = [str(exe), "--data-dir", str(root / label), "device"]
            device = subprocess.check_output([*cmd, "init"], text=True).strip().split()[-1]
            code = manage("issue", owner, device=device, tenant="Probe")["code"]
            subprocess.run([*cmd, "pair", "--url", url, "--tenant", "Probe"], input=code + "\n",
                           check=True, text=True)
        subprocess.run(
            ["cargo", "test", *flags, "isolated_peer_roundtrip", "--", "--ignored"],
            env={**os.environ, "AGENT_MAIL_PROBE_ROOT": str(root)}, check=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--wrangler", type=Path, required=True)
    parser.add_argument("--release", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        probe(Path(tmp), args.wrangler, args.release)
