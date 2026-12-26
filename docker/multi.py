"""Host orchestrator and container actor for the isolated two-tenant stress test."""
import json
import os
import secrets
import sqlite3
import sys
import threading
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

PAIRS = {"alice": "bob", "carol": "dave"}
PEER = PAIRS | {v: k for k, v in PAIRS.items()}
TENANT = {"alice": "red", "bob": "red", "carol": "blue", "dave": "blue"}
URL = "https://relay:8443"
COUNT = 65


def check(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def run_multi(actor_class):
    credentials = {name: secrets.token_urlsafe(32) for name in PEER}
    shadows = {name: secrets.token_urlsafe(32) for name in PAIRS.values()}
    identities, batches = {}, {}
    for phase, names in (("pair", PEER), ("burst", PAIRS), ("interrupt", PAIRS.values()), ("recover", PEER)):
        with ExitStack() as stack:
            actors = {name: actor_class(name, stack) for name in names}
            relay = actor_class("relay", stack)
            for name, actor in actors.items():
                identity = actor.receive()
                check(identities.setdefault(name, identity) == identity, "Lost device or mailbox after restart")
            registry = {token: {"tenant": TENANT[name], "device": identities[name]["device"]}
                        for name, token in credentials.items()}
            for name, token in shadows.items():
                other = "red" if TENANT[name] == "blue" else "blue"
                registry[token] = {"tenant": other, "device": identities[name]["device"]}
            relay.send(registry)
            cert = relay.receive()
            for name, actor in actors.items():
                foreign = "alice" if TENANT[name] == "blue" else "carol"
                actor.send({"token": credentials[name], "phase": phase, "cert": cert,
                            "foreign": identities[foreign]["device"], "peer": identities[PEER[name]],
                            "shadow": shadows.get(name), "ids": batches.get(TENANT[name])})
                # Establish the six observers before traffic begins. This avoids conflating
                # concurrent cold-start upgrade limits with delivery isolation.
                if phase == "pair":
                    check(actor.receive() == "ready", "Missing WSS ready")
            if phase == "pair":
                for sender, receiver in PEER.items():
                    actors[sender].request("publish", None)
                    for name, actor in actors.items():
                        actor.send(["observe", name == receiver])
                    for actor in actors.values():
                        actor.receive()
                for actor in actors.values():
                    actor.request("directory", None)
                print("PASS same titles and tags, cross-tenant 404, targeted WSS, duplicate POST", flush=True)
                print("PASS same device ID in both tenants, no foreign WSS, read or DELETE", flush=True)
            elif phase == "burst":
                for name, actor in actors.items():
                    batches[TENANT[name]] = actor.receive()
                check(len(set(batches["red"] + batches["blue"])) == 2 * COUNT, "Message ID collision")
                print("PASS simultaneous offline bursts, 65 per tenant, pages 32 + 32 + 1", flush=True)
            elif phase == "interrupt":
                for actor in actors.values():
                    check(actor.receive() == "committed", "Failed to reproduce lost transport ACK")
                print("PASS first packet committed on both devices, transport DELETE withheld", flush=True)
            else:
                for actor in actors.values():
                    check(actor.receive() == "settled", "Missing receipt or stale delivery")
                print("PASS 130 unique messages, 130 created events, 130 wake leases, 130 receipts", flush=True)
            for actor in actors.values():
                actor.stop()


def pair(replica, name, config, api):
    from node import report
    from websockets.sync.client import connect

    from agent_mail.sync import directory
    from agent_mail.sync.client import exchange
    from agent_mail.sync.crypto import Card

    peer = config["peer"]
    directory.pair(replica, Card(**peer["card"]), peer["pin"], share_all=True)
    with ExitStack() as stack:
        def subscribe(token):
            auth = {"Authorization": "Bearer " + token}
            stream = stack.enter_context(connect("wss://relay:8443/v1/events",
                                                 additional_headers=auth, proxy=None))
            check(json.loads(stream.recv(timeout=4))["type"] == "ready", "No ready event")
            return stream

        socket = subscribe(config["token"])
        shadow = subscribe(config["shadow"]) if config["shadow"] else None
        report("ready")
        for line in sys.stdin:
            action, expected = json.loads(line)
            if action == "stop":
                return
            if action == "publish":
                packet, = replica.pending()
                foreign = {**packet, "to": config["foreign"]}
                check(api.post("/v1/messages", json=foreign).status_code == 404, "Foreign recipient accepted")
                for duplicate in (False, True):
                    response = api.post("/v1/messages", json=packet).raise_for_status().json()
                    check(response["duplicate"] == duplicate, "Unexpected relay deduplication result")
                replica.submitted(packet["id"])
            elif action == "observe":
                if expected:
                    check(json.loads(socket.recv(timeout=4)) == {"type": "mail"}, "Missing mail hint")
                for stream in (socket, shadow):
                    if stream is None:
                        continue
                    try:
                        stream.recv(timeout=.25)
                    except TimeoutError:
                        pass
                    else:
                        raise RuntimeError("Unexpected cross-device, cross-tenant or duplicate WSS event")
            elif action == "directory":
                if shadow is not None:
                    from agent_mail.sync.client import client

                    packet, = api.get("/v1/messages").raise_for_status().json()["messages"]
                    with client(URL, config["shadow"]) as other:
                        check(not other.get("/v1/messages").raise_for_status().json()["messages"],
                              "Cross-tenant read")
                        check(other.delete("/v1/messages/" + packet["id"]).status_code == 404,
                              "Cross-tenant DELETE")
                stats = exchange(replica, api)
                check(stats["received"] == 1 and not stats["rejected"], "Directory import failed")
                result = replica.store.search("shared")["sessions"]
                with replica.store.reader() as db:
                    expected_ids = {replica.store.identity(db, name), peer["box"]}
                check(len(result) == 2 and {r["mailbox_id"] for r in result} == expected_ids,
                      "Incorrect namesake directory")
            else:
                raise ValueError(action)
            report(True)


def burst(replica, name, config, api):
    from node import report

    from agent_mail.sync.client import exchange

    def submit(number):
        return replica.store.send(name, f"{replica.tenant}-{number}", str(number), target=config["peer"]["box"])

    # Concurrent retries use the original request ID even when the first outcome is unknown.
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(submit, [i for i in range(COUNT) for _ in range(2)]))
    for a, b in zip(rows[::2], rows[1::2], strict=True):
        check(a["message_id"] == b["message_id"] and a["duplicate"] != b["duplicate"], "Duplicate local write")
    # First POST succeeds but the sender has not recorded it yet. exchange must retry the same ID.
    packet = replica.pending()[0]
    api.post("/v1/messages", json=packet).raise_for_status()
    for expected in (32, 32, 1, 0):
        check(exchange(replica, api)["sent"] == expected, "Unexpected sender batch size")
    report([r["message_id"] for r in rows[::2]])


def audit(replica, name, config):
    from node import until

    from agent_mail.delivery import WakeLeases
    from agent_mail.events import changes

    store = replica.store
    ids = config["ids"]
    if name not in PAIRS:
        until(lambda: len(store.history(name, limit=100)["messages"]) == COUNT)
        leases = WakeLeases(store)

        def consume():
            accepted = []
            while claim := leases.claim(name):
                mid, ticket = claim
                leases.accepted(mid, ticket, thread=name)
                body = store.read_message(name, mid)["message"]["body"]
                check(body == f"{replica.tenant}-{ids.index(mid)}", "Foreign or mismatched payload")
                store.ack(name, mid)
                accepted.append(mid)
            return accepted

        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(consume) for _ in range(2)]
            check(Counter(jobs[0].result() + jobs[1].result()) == Counter(ids), "Duplicate or missed wake")
        check(leases.claim(name) is None, "Second wake after acceptance")
        cursor, created = "", []
        while True:
            page = changes(store, name, cursor, limit=32)
            created.extend(e["message_id"] for e in page["events"] if e["kind"] == "created")
            if not page["more"]:
                break
            cursor = page["cursor"]
        check(Counter(created) == Counter(ids), "Lost or duplicated creation event")

    def done():
        rows = store.history(name, limit=100)["messages"]
        with store.reader() as db:
            pending = db.execute("SELECT 1 FROM sync_out WHERE sent=0").fetchone()
            check(not db.execute("SELECT 1 FROM sync_rejected").fetchone(), "Unexpected quarantine")
            check(not db.execute("SELECT 1 FROM sync_deferred").fetchone(), "Unexpected deferred envelope")
        return not pending and all(r["acked_at"] for r in rows) and Counter(r["id"] for r in rows) == Counter(ids)

    until(done)


def main(name):
    import certifi
    from node import report, test_replica, until

    from agent_mail.sync import daemon
    from agent_mail.sync.client import client

    os.umask(0o077)
    replica = test_replica(TENANT[name])
    box = replica.store.register(name, "Shared", tags=["shared"])["mailbox_id"]
    report({"box": box, "device": replica.device, "pin": replica.device_card.fingerprint,
            "card": vars(replica.device_card)})
    config = json.loads(input())
    Path(certifi.where()).write_text(config["cert"])
    os.environ["SSL_CERT_FILE"] = certifi.where()
    with client(URL, config["token"]) as api:
        if config["phase"] == "pair":
            return pair(replica, name, config, api)
        if config["phase"] == "burst":
            burst(replica, name, config, api)
        elif config["phase"] == "interrupt":
            page = api.get("/v1/messages").raise_for_status().json()["messages"]
            check(len(page) == 32 and replica.receive(page[0]), "Missing first page")
            report("committed")
        else:
            # Observe the actual sync loop inside this one-use process only.
            stats = Counter()
            exchange = daemon.exchange
            original_report = daemon._report

            def diagnose(message, exc):
                if isinstance(exc, sqlite3.OperationalError):
                    location = traceback.extract_tb(exc.__traceback__)[-1]
                    code = getattr(exc, "sqlite_errorname", "unknown")
                    print(name, code, Path(location.filename).name, location.lineno, file=sys.stderr)
                original_report(message, exc)

            def measure(replica, session):
                result = exchange(replica, session)
                stats.update(result)
                return result

            daemon.exchange = measure
            daemon._report = diagnose
            stop = threading.Event()
            task = threading.Thread(target=daemon.watch, args=(replica, URL, config["token"], stop), daemon=True)
            task.start()
            try:
                audit(replica, name, config)
                until(lambda: not api.get("/v1/messages").raise_for_status().json()["messages"])
                if name not in PAIRS:
                    until(lambda: stats["duplicates"] >= 1)
                report("settled")
                input()
            finally:
                stop.set()
                task.join(10)
                check(not task.is_alive(), "watch shutdown timeout")
            return None
    input()
    return None


if __name__ == "__main__":
    main(sys.argv[1])
