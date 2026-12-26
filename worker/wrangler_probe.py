"""Run the real wrangler.toml in local mode using an isolated, disposable workspace."""
import argparse
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

from worker.member_probe import run


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextmanager
def local(users, wrangler, folder, *, portal_operator=None):
    for source in ("index.mjs", "relay.mjs", "queue.mjs", "portal-page.mjs", "password-page.mjs", "wrangler.toml"):
        shutil.copyfile(Path(__file__).parent / source, folder / source)
    secrets_text = "AGENT_MAIL_DEVICES='" + json.dumps(users) + "'\n"
    if portal_operator:
        secrets_text = f"AGENT_MAIL_OPERATOR='{portal_operator}'\n"
    else:
        shutil.copyfile(Path(__file__).with_name("fixture.mjs"), folder / "index.mjs")
        config = folder / "wrangler.toml"
        settings = config.read_text(encoding="utf8").split('[[durable_objects.bindings]]')[0]
        settings += '[[durable_objects.bindings]]\nname="MAILBOXES"\nclass_name="TenantQueue"\n'
        settings += '[[migrations]]\ntag="v1"\nnew_sqlite_classes=["TenantQueue"]\n'
        config.write_text(settings, encoding="utf8")
    (folder / ".dev.vars").write_text(secrets_text, encoding="utf8")
    address = port()
    origin = f"http://127.0.0.1:{address}"
    command = [shutil.which("node"), str(wrangler.resolve()), "dev", "--local", "--ip", "127.0.0.1",
               "--port", str(address), "--inspector-ip", "127.0.0.1", "--inspector-port", str(port()),
               "--persist-to", str(folder / "state"), "--log-level", "error"]
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("CLOUDFLARE_", "CF_", "AGENT_MAIL_", "WRANGLER_"))
           and not k.lower().endswith("_proxy")}
    env.update(CI="1", WRANGLER_SEND_METRICS="false", WRANGLER_LOG_PATH=str(folder / "diagnostic.log"))
    # On Windows a workerd descendant can keep an inherited file handle open
    # after taskkill returns. Wrangler already writes diagnostic.log above.
    output = Path(os.devnull) if os.name == "nt" else folder / "process.log"
    with output.open("wb") as log:
        proc = subprocess.Popen(command, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT, start_new_session=os.name != "nt")
        try:
            deadline = time.monotonic() + 40
            with httpx.Client(timeout=1, trust_env=False) as api:
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        raise RuntimeError(f"Wrangler dev exited at startup ({proc.returncode})")
                    try:
                        if api.get(origin + "/v1/me").status_code == 401:
                            break
                    except httpx.TransportError:
                        time.sleep(.25)
                else:
                    raise TimeoutError("Wrangler local authentication endpoint did not start")
            print("Local Wrangler ready", flush=True)
            yield origin
        finally:
            if proc.poll() is None:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False)
                else:
                    import signal

                    os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--wrangler", required=True, type=Path, help="Path to wrangler/bin/wrangler.js")
    args = parser.parse_args()
    if not shutil.which("node") or not args.wrangler.is_file():
        parser.error("Select Node in fnm and provide a local wrangler.js")
    with tempfile.TemporaryDirectory() as tmp:
        run(args.wrangler, Path(tmp), runtime=local)
