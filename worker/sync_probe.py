"""Windows-only HTTP request count / failure-injection probe for the real Rust sync client."""
import argparse
import json
import secrets
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

from agent_mail.local_store import Mailboxes
from agent_mail.sync import daemon
from agent_mail.sync.client import exchange
from agent_mail.sync.crypto import Device
from agent_mail.sync.replica import Replica
from worker.probe import serve


def probe(root, exe):
    tenant = "批量同步.Test-1"
    db = root / "agent-mail.sqlite3"
    key = Path(str(db) + ".device")
    device = Device.generate()
    device.save(key)
    a = Replica(Mailboxes(db), device, tenant)
    b = Replica(Mailboxes(root / "b.db"), Device.generate(), tenant)
    x = a.store.register("x", "Alice")["mailbox_id"]
    y = b.store.register("y", "Bob")["mailbox_id"]
    a.pair(x, b.card(y), b.card(y).fingerprint, "Bob")
    b.pair(y, a.card(x), a.card(x).fingerprint, "Alice")
    tokens = {f"amw_{secrets.token_urlsafe(32)}": {"tenant": tenant, "device": p.device} for p in [a, b]}
    ta, tb = tokens
    requests = []
    mode = ""

    class Meter(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def forward(self):
            requests.append(self.path)
            headers = {"Authorization": self.headers["Authorization"], "Content-Type": "application/json"}
            data = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            batch = self.path == "/v1/sync"
            if batch and mode in {"legacy", "denied"}:
                status, content = (404 if mode == "legacy" else 401), b"{}"
            elif batch and mode == "no-ack" and json.loads(data)["ack"]:
                status, content = 503, b"{}"
            else:
                r = relay.request(self.command, self.path, headers=headers, content=data)
                status, content = r.status_code, r.content
                if batch and mode == "lost":
                    status, content = 503, b"{}"
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        do_GET = do_POST = do_DELETE = forward

    def sync(kind="", *, error=False):
        nonlocal mode
        mode = kind
        requests.clear()
        p = subprocess.run([exe, "--data-dir", root, "sync"], check=False, capture_output=True, timeout=30)
        assert bool(p.returncode) == error, (requests, p.returncode, p.stderr[:120])
        return len(requests)

    with serve(tokens) as origin, httpx.Client(base_url=origin, trust_env=False) as relay, \
            ThreadingHTTPServer(("127.0.0.1", 0), Meter) as meter:
        threading.Thread(target=meter.serve_forever, daemon=True).start()
        try:
            daemon.enable(db, key, tenant, f"http://127.0.0.1:{meter.server_port}", ta)
            relay.headers["Authorization"] = "Bearer " + tb
            for count in (0, 1, 32):
                for kind in ("legacy", "batch"):
                    for i in range(count):
                        tag = f"{kind}-{count}-{i}"
                        a.store.send("x", tag, tag, target=y)
                        b.store.send("y", tag, tag, target=x)
                    exchange(b, relay)
                    n = sync(kind)
                    if kind == "legacy":
                        assert requests[0] == "/v1/sync" and n == 3 + 2 * count
                        print(f"{count} each way: legacy {n - 1} (+1 compatibility request)")
                    else:
                        assert requests == ["/v1/sync"] * (1 if count == 0 else 2)
                        print(f"{count} each way: batch {n}")
                    exchange(b, relay)
                    for store in (a.store, b.store):
                        with store.reader() as conn:
                            assert not conn.execute("SELECT 1 FROM sync_out WHERE sent=0").fetchone()
                            if count:
                                assert conn.execute("SELECT count(*) FROM messages WHERE body LIKE ?",
                                                    (f"{kind}-{count}-%",)).fetchone()[0] == 2 * count

            a.store.send("x", "upload-retry", "retry", target=y)
            assert sync("denied", error=True) == 1
            assert sync("lost", error=True) == 1
            assert sync() == 1
            assert len(relay.get("/v1/messages").json()["messages"]) == 1
            exchange(b, relay)
            mid = b.store.send("y", "ack-retry", "retry", target=x)["message_id"]
            exchange(b, relay)
            assert sync("no-ack", error=True) == 2
            with a.store.reader() as conn:
                assert conn.execute("SELECT 1 FROM messages WHERE id=?", (mid,)).fetchone()
            assert sync() == 2
            assert sync() == 1
            with a.store.reader() as conn:
                assert conn.execute("SELECT count(*) FROM messages WHERE id=?", (mid,)).fetchone()[0] == 1
                assert not conn.execute("SELECT 1 FROM sync_rejected").fetchone()
            print("PASS no downgrade on 401/503, idempotent upload and post-commit ACK retry")
        finally:
            meter.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", required=True, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        probe(Path(tmp).resolve(), args.exe.resolve(strict=True))
