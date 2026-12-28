"""Disposable Rust channel devices and a local managed workerd relay."""
import asyncio
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace


def run(actor, stack):
    devices = [actor(name, stack) for name in ("alice", "bob")]
    relay = actor("relay", stack)
    relay.send(secrets.token_urlsafe(32))
    cert = relay.receive()
    ids = [d.receive() for d in devices]
    if len(set(ids)) != 2:
        raise RuntimeError("Expected separate device identities")
    codes = relay.request("enroll", ids)
    for d, code in zip(devices, codes, strict=True):
        d.send([cert, code])
    cards = [d.receive() for d in devices]
    for d, card in zip(devices, reversed(cards), strict=True):
        d.send(card)
    for d in devices:
        if d.receive() != "paired":
            raise RuntimeError("Peer registration failed")
    print("PASS managed enrollment and two pinned cards", flush=True)
    for action in ("start", "discover", "ask", "verify"):
        selected = devices[:1] if action == "ask" else devices
        for d in selected:
            d.send([action, None])
        for d in selected:
            result = d.receive()
            if action == "verify":
                print(d.name, result, flush=True)
            elif result is not True:
                raise RuntimeError(action)
        print("PASS", action, flush=True)
    metrics = relay.request("metrics", None)
    print("Relay", metrics, flush=True)
    if metrics.get("per_device") != [1, 1]:
        raise RuntimeError("Expected one WebSocket per device")
    for d in devices:
        d.stop()


def config(template, operator):
    modules = ["index.mjs", "portal-page.mjs", "password-page.mjs"]
    for file in modules:
        shutil.copyfile(Path("/app/worker", file), file)
    return (template.replace('embed "fixture.mjs"', 'embed "index.mjs"'
                             '), (name="portal-page.mjs", esModule=embed "portal-page.mjs"), '
                             '(name="password-page.mjs", esModule=embed "password-page.mjs"')
            .replace("TenantQueue", "MailQueue")
            .replace('name="AGENT_MAIL_DEVICES", text=' + json.dumps(json.dumps(operator)),
                     'name="AGENT_MAIL_OPERATOR", text=' + json.dumps(operator) +
                     '), (name="ACCOUNTS", durableObjectNamespace=(className="MailAccounts")')
            .replace('durableObjectNamespaces = [', 'durableObjectNamespaces = ['
                     '(className="MailAccounts",uniqueKey="local-accounts",enableSql=true),'))


def issue(operator, ids):
    import httpx

    url = "http://127.0.0.1:8787"
    with httpx.Client(base_url=url, trust_env=False) as client:
        def post(action, key, **data):
            res = client.post("/manage/" + action, headers={"Origin": url, "Authorization": "Bearer " + key},
                              json=data)
            res.raise_for_status()
            return res.json()

        owner = post("signup", operator, username="Probe")["owner"]
        return [post("issue", owner, tenant="Probe", device=i)["code"] for i in ids]


class Store:
    def reader(self):
        db = sqlite3.connect("file:/state/agent-mail.sqlite3?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        return closing(db)

    def history(self, thread):
        with self.reader() as db:
            return {"messages": db.execute(
                "SELECT m.* FROM messages m JOIN sessions s ON s.id IN (m.sender, m.recipient) "
                "WHERE s.thread=? ORDER BY m.seq", (thread,)).fetchall()}

    def search(self, query):
        with self.reader() as db:
            return {"sessions": db.execute(
                "SELECT id FROM sessions JOIN sync_peers ON id=box WHERE title LIKE ?",
                ("%" + query + "%",)).fetchall()}

    def drained(self):
        with self.reader() as db:
            return (db.execute("SELECT count(*) FROM sync_out WHERE sent=1").fetchone()[0] == 2
                    and not db.execute("SELECT 1 FROM sync_out WHERE sent<>1").fetchone()
                    and not db.execute("SELECT 1 FROM sync_deferred").fetchone()
                    and not db.execute("SELECT 1 FROM sync_rejected").fetchone())


def device(name):
    from dsh_actor import endpoint
    from node import report, until

    exe = "/build/target/release/agent-mail"
    os.environ["AGENT_MAIL_BIN"] = exe
    cmd = [exe, "--data-dir", "/state"]

    def cli(*args, **kwargs):
        return subprocess.check_output([*cmd, "device", *args], text=True, timeout=15, **kwargs).strip()

    report(cli("init").split()[-1])
    cert, code = json.loads(input())
    Path("cert.pem").write_text(cert)
    os.environ["SSL_CERT_FILE"] = "/state/cert.pem"
    cli("pair", "--url", "https://relay:8443", "--tenant", "Probe", input=code + "\n")
    fingerprint = cli("export-device", "card.json").split()[-1]
    report([Path("card.json").read_text(), fingerprint])
    card, pin = json.loads(input())
    Path("peer.json").write_text(card)
    cli("pair-device", "peer.json", "--fingerprint", pin, "--all")
    report("paired")
    store = Store()
    with endpoint(SimpleNamespace(store=store), name) as client:
        extra = subprocess.Popen([*cmd, "mcp", "--harness", "test", "--session", "observer"],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            hello = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "clientInfo": {"name": "probe", "version": "1"},
                "capabilities": {}}}
            print(json.dumps(hello), file=extra.stdin, flush=True)
            if "result" not in json.loads(extra.stdout.readline()):
                raise RuntimeError("Observer MCP initialization failed")
            print(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                  file=extra.stdin, flush=True)
            for line in sys.stdin:
                action, _ = json.loads(line)
                if action == "stop":
                    break
                if action == "presence":
                    page = json.loads(subprocess.check_output([*cmd, "sessions", "bob-tag"], timeout=8))
                    report([m["presence"] for m in page["sessions"]])
                    continue
                result = getattr(client, action)()
                if action == "verify":
                    until(store.drained)
                    if extra.poll() is not None:
                        raise RuntimeError("Observer exited")
                report(result)
        finally:
            extra.stdin.close()
            extra.wait(timeout=10)


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1] == "relay":
        from node import relay

        asyncio.run(relay(config))
    else:
        device(sys.argv[1])
