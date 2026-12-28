"""Ephemeral Docker lab actor. Never use these test keys for production."""
import asyncio
import json
import os
import ssl
import sys
import threading
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, x25519
from cryptography.x509.oid import NameOID


def report(value):
    print("LAB " + json.dumps(value), flush=True)


def certificate():
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "relay")])
    now = datetime.now(UTC)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=12))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("relay")]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False),
                           critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    Path("key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                               serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    Path("cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))


UPGRADES = Counter()
BY_DEVICE = Counter()


async def proxy(reader, writer):
    UPGRADES["tls" if writer.get_extra_info("ssl_object") else "plain"] += 1
    remote, connection = await asyncio.open_connection("127.0.0.1", 8787)

    async def copy(source, dest):
        first = True
        try:
            while data := await source.read(65536):
                if first:
                    if source is reader:
                        UPGRADES["requests"] += 1
                    if data.startswith(b"GET /v1/events "):
                        UPGRADES["events"] += 1
                    if data.startswith(b"HTTP/1.1 101 "):
                        UPGRADES["upgraded"] += 1
                        BY_DEVICE[writer.get_extra_info("peername")[0]] += 1
                    first = False
                dest.write(data)
                await dest.drain()
        finally:
            dest.close()

    await asyncio.gather(copy(reader, connection), copy(remote, writer), return_exceptions=True)


async def relay(managed=None):
    from worker.probe import CONFIG

    users = json.loads(input())
    Path("data").mkdir(exist_ok=True)
    for filename in ("fixture.mjs", "queue.mjs", "relay.mjs"):
        Path(filename).write_bytes(Path("/app/worker", filename).read_bytes())
    config = CONFIG.replace("PORT", "8787").replace("REGISTRY", json.dumps(json.dumps(users)))
    if managed:
        config = managed(config, users)
    Path("config.capnp").write_text(config)
    if not Path("cert.pem").exists():
        certificate()
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain("cert.pem", "key.pem")
    proc = await asyncio.create_subprocess_exec("workerd", "serve", "config.capnp",
                                                stdin=asyncio.subprocess.DEVNULL)
    plain = None
    try:
        for _ in range(100):
            try:
                _, backend = await asyncio.open_connection("127.0.0.1", 8787)
                backend.close()
                break
            except OSError:
                await asyncio.sleep(.05)
        else:
            raise TimeoutError("workerd did not start")
        server = await asyncio.start_server(proxy, "0.0.0.0", 8443, ssl=tls)
        if os.environ.get("LAB_LOOPBACK_BRIDGE") == "1":
            plain = await asyncio.start_server(proxy, "0.0.0.0", 8081)
        async with server:
            report(Path("cert.pem").read_text())
            command = json.loads(await asyncio.to_thread(input))
            while command[0] in ("direct", "metrics") or (managed and command[0] == "enroll"):
                if command[0] == "enroll":
                    from dsh_native import issue

                    report(await asyncio.to_thread(issue, users, command[1]))
                elif command[0] == "direct":
                    from observe import handshakes

                    report(await asyncio.to_thread(handshakes, "ws://127.0.0.1:8787", *command[1]))
                else:
                    metrics = dict(UPGRADES)
                    if managed:
                        metrics["per_device"] = sorted(BY_DEVICE.values())
                    report(metrics)
                command = json.loads(await asyncio.to_thread(input))
            if command[0] == "outage":
                proc.kill()
                await proc.wait()
    finally:
        if plain is not None:
            plain.close()
            await plain.wait_closed()
        if proc.returncode is None:
            proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 2)
        except TimeoutError:
            proc.kill()
            await proc.wait()


def until(check):
    deadline = time.monotonic() + 20
    while not (result := check()):
        if time.monotonic() > deadline:
            raise TimeoutError("mail condition")
        time.sleep(.1)
    return result


def test_replica(tenant):
    from agent_mail.local_store import Mailboxes
    from agent_mail.sync.crypto import Device
    from agent_mail.sync.replica import Replica

    # Private keys live only on this disposable, unshared test volume.
    if not Path("key").exists():
        key = Device.generate()
        Path("key").write_bytes(key.encryption.private_bytes_raw() + key.signing.private_bytes_raw())
    raw = Path("key").read_bytes()
    key = Device(x25519.X25519PrivateKey.from_private_bytes(raw[:32]),
                 ed25519.Ed25519PrivateKey.from_private_bytes(raw[32:]))
    return Replica(Mailboxes(Path("/state/mail.db")), key, tenant)


def observe_events(emit):
    """Record actual frames in a disposable observer, independent of the sync transport."""
    from websockets.asyncio.client import ClientConnection as Async
    from websockets.exceptions import ConnectionClosed
    from websockets.sync.client import ClientConnection as Sync

    receive, async_receive = Sync.recv, Async.recv

    def closed(exc):
        emit("revoked" if exc.rcvd and exc.rcvd.code == 1008 else "closed")

    def observe(connection, *args, **kwargs):
        try:
            payload = receive(connection, *args, **kwargs)
        except ConnectionClosed as exc:
            closed(exc)
            raise
        emit(json.loads(payload)["type"])
        return payload

    async def async_observe(connection, *args, **kwargs):
        try:
            payload = await async_receive(connection, *args, **kwargs)
        except ConnectionClosed as exc:
            closed(exc)
            raise
        emit(json.loads(payload)["type"])
        return payload

    Sync.recv = observe
    Async.recv = async_observe


def device(name):
    import certifi
    import websockets.sync.client

    from agent_mail.sync import directory, invite
    from agent_mail.sync.client import client
    from agent_mail.sync.crypto import Card
    from agent_mail.sync.daemon import watch

    replica = test_replica("lab")
    store = replica.store
    store.register(name, name, tags=[name + "-tag"])
    report([vars(replica.device_card), replica.device_card.fingerprint, replica.device])
    conf = json.loads(input())
    # Limit TLS trust to this container. Both HTTPS and WSS validate the relay hostname.
    Path(certifi.where()).write_text(conf["cert"])
    os.environ["SSL_CERT_FILE"] = certifi.where()
    url = "https://relay:8443"

    def require_denied(credential, status):
        try:
            with websockets.sync.client.connect(
                "wss://relay:8443/v1/events",
                additional_headers={"Authorization": "Bearer " + credential}, proxy=None, open_timeout=4,
            ):
                raise RuntimeError("Unexpected WebSocket grant")
        except websockets.exceptions.InvalidStatus as exc:
            if exc.response.status_code != status:
                raise RuntimeError("Wrong WS denial status") from exc

    card, fingerprint, peer_id = conf["peer"]
    token = conf["token"]
    if conf["pair"]:
        peer = Card(**card)
        if conf["dynamic"] and name == "alice":
            invite.verify_peer(replica, peer, fingerprint)
            member = invite.membership(replica, url, token, peer_id)
            with client(url, member) as api:
                if api.get("/v1/messages").status_code != 403:
                    raise RuntimeError("Pending credential allowed to receive")
            require_denied(member, 403)
            report(invite.issue(replica, peer, fingerprint, url, member))
        if conf["dynamic"] and name == "bob":
            peer, token = invite.inspect_invite(replica, conf["invitation"], fingerprint, url)
            with client(url, token) as api:
                if api.delete("/v1/devices/" + peer_id).status_code != 403:
                    raise RuntimeError("Non-admin device allowed to revoke")
            Path("token").write_text(token)
        directory.pair(replica, peer, fingerprint, share_all=True)
    elif conf["dynamic"] and name == "bob":
        token = Path("token").read_text()
    stop = threading.Event()
    # Observe real WSS events independently of daemon polling and HTTP fallback.
    events = []
    observe_events(events.append)
    worker = threading.Thread(target=watch, args=(replica, url, token, stop))
    worker.start()
    try:
        for line in sys.stdin:
            action, data = json.loads(line)
            if action == "stop":
                break
            if action == "discover":
                target, = until(lambda name=data: store.search(name + "-tag")["sessions"])
                report(target["mailbox_id"])
            elif action == "event":
                report(until(lambda kind=data: kind in events))
            elif action == "revoke":
                invite.membership(replica, url, token, peer_id, remove=True)
                directory.revoke(replica, peer_id)
                report(True)
            elif action == "denied":
                until(lambda: "revoked" in events)
                with client(url, token) as api:
                    if api.get("/v1/me").status_code != 401:
                        raise RuntimeError("Revoked credential still accepted")
                require_denied(token, 401)
                report(True)
            elif action == "resubscribed":
                report(until(lambda: events.count("ready") >= 2))
            elif action == "queue-local":
                outgoing = store.send(name, "outage", "outage-request", target=data)["message_id"]
                with store.reader() as db:
                    if not db.execute("SELECT 1 FROM sync_out WHERE message=? AND sent=0", (outgoing,)).fetchone():
                        raise ValueError("Expected local-only outbox item")
                report(outgoing)
            elif action == "ack-outage":
                until(lambda: len(store.history(name)["messages"]) == 3)
                if store.read_message(name, data)["message"]["body"] != "outage":
                    raise ValueError("Unexpected message after outage")
                store.ack(name, data)
                report(True)
            elif action == "send":
                mid = store.send(name, "offline", "request", target=data)["message_id"]
                retry = store.send(name, "offline", "request", target=data)
                if not retry["duplicate"] or retry["message_id"] != mid:
                    raise ValueError("Lost idempotency")

                def submitted(mid=mid):
                    with store.reader() as db:
                        return db.execute("SELECT 1 FROM sync_out WHERE message=? AND sent=1", (mid,)).fetchone()

                until(submitted)
                report(mid)
            elif action == "reply":
                until(lambda: store.history(name)["messages"])
                if store.read_message(name, data)["message"]["body"] != "offline":
                    raise ValueError("Unexpected body")
                store.ack(name, data)
                report(store.send(name, "answer", "reply", reply_to=data)["message_id"])
            elif action == "check":
                def checked(data=data):
                    rows = store.history(name)["messages"]
                    return (len(rows) == 2 and rows[0]["acked_at"] and rows[1]["reply_to"] == data[0]
                            and rows[1]["body"] == "answer" and rows[1]["id"] == data[1])

                until(checked)
                store.read_message(name, data[1])
                store.ack(name, data[1])
                report(True)
            elif action == "settled":
                def settled(count=data):
                    rows = store.history(name)["messages"]
                    with store.reader() as db:
                        pending = db.execute("SELECT 1 FROM sync_out WHERE sent=0").fetchone()
                        rejected = db.execute("SELECT 1 FROM sync_rejected").fetchone()
                        deferred = db.execute("SELECT 1 FROM sync_deferred").fetchone()
                    return (not pending and not rejected and not deferred and len(rows) == count
                            and all(r["acked_at"] for r in rows))

                report(until(settled))
            else:
                raise ValueError("Unknown command")
    finally:
        stop.set()
        worker.join(10)
        if worker.is_alive():
            raise TimeoutError("watch failed to shut down")


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1] == "relay":
        asyncio.run(relay())
    else:
        device(sys.argv[1])
