"""Run identical HTTP probes against Bun SQLite or a local Cloudflare workerd."""
import argparse
import json
import os
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
import uuid
from contextlib import contextmanager, nullcontext
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parent
CONFIG = """
using Workerd = import "/workerd/workerd.capnp";
const config :Workerd.Config = (
 services = [(name = "relay", worker = (
   modules = [(name="index.mjs", esModule=embed "fixture.mjs"),
              (name="queue.mjs", esModule=embed "queue.mjs"),
              (name="relay.mjs", esModule=embed "relay.mjs")],
   compatibilityDate = "2026-01-01",
   bindings = [(name="AGENT_MAIL_DEVICES", text=REGISTRY),
               (name="MAILBOXES", durableObjectNamespace=(className="TenantQueue"))],
   durableObjectNamespaces = [(className="TenantQueue",uniqueKey="probe-only",enableSql=true)],
   durableObjectStorage = (localDisk="store")
 )), (name="store", disk=(path="data",writable=true))],
 sockets = [(name="http", address="127.0.0.1:PORT", http=(), service="relay")]
);
"""


@contextmanager
def serve(users, workerd=None, folder=None):
    """Run an isolated loopback relay. Pass a private folder to keep the queue between runs."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    origin = f"http://127.0.0.1:{port}"
    with (tempfile.TemporaryDirectory() if folder is None else nullcontext(folder)) as temp:
        storage = Path(temp).resolve()
        storage.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=storage) as runtime:
            env = dict(os.environ)
            if workerd:
                (storage / "data").mkdir(exist_ok=True)
                for name in ("fixture.mjs", "queue.mjs", "relay.mjs"):
                    shutil.copyfile(ROOT / name, Path(runtime, name))
                config = CONFIG.replace("PORT", port).replace('path="data"', 'path="../data"')
                config = config.replace("REGISTRY", json.dumps(json.dumps(users)))
                Path(runtime, "config.capnp").write_text(config, encoding="utf-8")
                cmd = [str(Path(workerd).resolve()), "serve", "config.capnp"]
            else:
                cmd = ["bun", str(ROOT / "local.mjs")]
                env.update(AGENT_MAIL_DEVICES=json.dumps(users), PORT=port, AGENT_MAIL_PATH=str(storage / "queue.db"))
            proc = subprocess.Popen(cmd, env=env, cwd=runtime)
            try:
                deadline = time.monotonic() + 8
                while True:
                    try:
                        with socket.create_connection(("127.0.0.1", int(port)), timeout=.2):
                            break
                    except OSError:
                        if proc.poll() is not None or time.monotonic() >= deadline:
                            raise
                        time.sleep(.1)
                yield origin
            finally:
                proc.terminate()
                proc.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workerd", type=Path)
    args = parser.parse_args()
    users = {secrets.token_urlsafe(): {"device": uuid.uuid4().hex, "tenant": x} for x in ("a", "a", "b")}
    a, b, c = users
    http = build_opener(ProxyHandler({}))

    def request(token, method="GET", endpoint="messages", obj=None, expected=200):
        data = None if obj is None else json.dumps(obj).encode()
        headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        try:
            result = http.open(Request(origin + "/v1/" + endpoint, data, headers, method=method), timeout=5)
        except HTTPError as err:
            result = err
        with result:
            if result.code != expected:
                raise RuntimeError(f"{method} {endpoint} expected {expected}, got {result.code}")
            return json.load(result)

    with tempfile.TemporaryDirectory() as folder:
        with serve(users, args.workerd, folder) as origin:
            if request(a, endpoint="me") != users[a]:
                raise RuntimeError("Identity mismatch")
            m = {"id": str(uuid.uuid4()), "to": users[b]["device"], "packet": "YWJj"}
            path = "messages/" + m["id"]
            request(c, "POST", obj=m, expected=404)
            request(a, "POST", obj=m, expected=201)
        with serve(users, args.workerd, folder) as origin:
            request(a, "POST", obj=m)
            if request(b)["messages"] != [{"from": users[a]["device"], **m}]:
                raise RuntimeError("Unexpected received packet")
            request(c, "DELETE", path, expected=404)
            request(b, "DELETE", path)
        with serve(users, args.workerd, folder) as origin:
            request(a, "POST", obj=m)
            if request(b)["messages"]:
                raise RuntimeError("Replay accepted")
            print("PASS: authenticated HTTP, two restarts, isolated tenants, dedup, ACK, replay suppression")


if __name__ == "__main__":
    main()
