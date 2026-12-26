"""Two-container diagnostics. Never print credentials, URLs or message contents."""
import asyncio
import json
import math
import os
import secrets
import sqlite3
import sys
import threading
import time
import traceback
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def summarize(outcomes):
    return {"counts": dict(Counter(outcome for outcome, _ in outcomes)),
            "ms": [latency for outcome, latency in outcomes if outcome == "ok"]}


def percentiles(samples):
    if not samples:
        return None
    values = sorted(samples)
    return [values[math.ceil(len(values) * p) - 1] for p in (.5, .95, 1)]


async def async_handshakes(token, count):
    from websockets.asyncio.client import connect
    from websockets.exceptions import WebSocketException

    async def open_one():
        stage = "open"
        start = time.monotonic()
        try:
            async with connect("wss://relay:8443/v1/events", additional_headers={"Authorization": "Bearer " + token},
                               proxy=None, compression=None, open_timeout=3, close_timeout=.5) as ws:
                stage = "ready"
                if json.loads(await asyncio.wait_for(ws.recv(), 3)) != {"type": "ready"}:
                    raise ValueError("Invalid event")
                return "ok", int(1000 * (time.monotonic() - start))
        except (OSError, WebSocketException, ValueError, EOFError) as exc:
            return stage + "_" + type(exc).__name__, 0

    return summarize(await asyncio.gather(*(open_one() for _ in range(count))))


def handshakes(origin, token, count, *, ordered=False):
    from websockets.exceptions import WebSocketException
    from websockets.sync.client import ClientConnection, connect

    class Ordered(ClientConnection):
        """Diagnostic only. Don't start reading TLS before flushing the opening request."""

        def __init__(self, *args, **kwargs):
            self.sent = threading.Event()
            super().__init__(*args, **kwargs)

        def send_data(self):
            super().send_data()
            self.sent.set()

        def recv_events(self):
            self.sent.wait(3)
            super().recv_events()

    barrier = threading.Barrier(count)

    def open_one(_):
        stage = "open"
        barrier.wait(timeout=5)
        start = time.monotonic()
        try:
            with connect(origin + "/v1/events", additional_headers={"Authorization": "Bearer " + token},
                         proxy=None, compression=None, open_timeout=3, close_timeout=.5,
                         create_connection=Ordered if ordered else None) as ws:
                stage = "ready"
                if json.loads(ws.recv(timeout=3)) != {"type": "ready"}:
                    raise ValueError("Invalid event")
                return "ok", int(1000 * (time.monotonic() - start))
        except (OSError, WebSocketException, ValueError, EOFError) as exc:
            if stage == "open" and "handshake response" in str(exc):
                stage = "upgrade"
            return stage + "_" + type(exc).__name__, 0

    with ThreadPoolExecutor(count) as pool:
        outcomes = list(pool.map(open_one, range(count)))
    return summarize(outcomes)


def require(value, reason):
    if not value:
        raise RuntimeError(reason)


def run_observation(actor_class, stack, args):
    receiver = actor_class("bob", stack)
    target, source = receiver.receive()
    token, sender = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    users = {token: {"tenant": "observe", "device": target}, sender: {"tenant": "observe", "device": source}}

    def start_relay():
        relay = actor_class("relay", stack)
        relay.send(users)
        return relay, relay.receive()

    relay, cert = start_relay()
    receiver.send({"token": token, "sender": sender, "cert": cert})
    if args.cold:
        variants = ("wss", "ordered", "async") if args.variant == "all" else (args.variant,)
        paths = (*variants, "direct")
        totals = {path: Counter() for path in paths}
        latency = {path: [] for path in paths}
        proxy = {path: Counter() for path in variants}
        last = Counter()
        for i in range(args.rounds):
            # The first WSS batch runs against a cold Durable Object.
            for path in paths:
                result = (receiver.request(path, args.fanout) if path != "direct" else
                          relay.request("direct", [token, args.fanout]))
                if path != "direct":
                    current = Counter(relay.request("metrics", None))
                    proxy[path].update(current - last)
                    last = current
                totals[path].update(result["counts"])
                latency[path].extend(result["ms"])
            if i == 0:
                print("First WSS batch", variants[0], dict(totals[variants[0]]), flush=True)
        print("Handshake totals", {path: dict(c) for path, c in totals.items()}, "success p50/p95/max ms",
              {k: percentiles(v) for k, v in latency.items()}, "TLS proxy",
              {k: dict(v) for k, v in proxy.items()}, flush=True)
        require(receiver.request("start", None), "Initial watch failed")
        print("Injected lock", receiver.request("lock", None), flush=True)
        print("After lock", receiver.request("probe", 0), flush=True)
        relay.stop("outage")
        require(receiver.request("offline", None), "Socket did not close")
        relay, renewed = start_relay()
        require(renewed == cert, "Lost test TLS identity")
        require(receiver.request("online", None), "Missing fresh WSS ready")
        print("After forced restart", receiver.request("probe", 1), flush=True)
        require(all(c["ok"] == args.rounds * args.fanout for c in totals.values()),
                "One or more raw handshake attempts failed; see aggregate counters")
    else:
        require(receiver.request("start", None), "Initial watch failed")
        start = time.monotonic()
        count = 0
        while time.monotonic() - start < args.soak_seconds:
            latest = receiver.request("probe", count)
            count += 1
            if count == 1 or count % 10 == 0:
                print("Observation", count, latest, flush=True)
            now = time.monotonic()
            time.sleep(max(0, min(args.interval, start + args.soak_seconds - now)))
        print("Observation complete", count, latest, flush=True)
    receiver.stop()
    print("PASS encrypted mail and confirmed processing, clean observer shutdown", flush=True)


def observer():
    import certifi
    from node import observe_events, report, test_replica, until

    from agent_mail.local_store import Mailboxes
    from agent_mail.sync import daemon
    from agent_mail.sync.client import client
    from agent_mail.sync.crypto import Device
    from agent_mail.sync.replica import Replica

    os.umask(0o077)
    dst = test_replica("observe")
    src = Replica(Mailboxes(Path("/state/sender.db")), Device.generate(), "observe")
    src_box = src.store.register("a", "test source")["mailbox_id"]
    dst_box = dst.store.register("b", "test target")["mailbox_id"]
    a, b = src.card(src_box), dst.card(dst_box)
    src.pair(src_box, b, b.fingerprint, "receiver")
    dst.pair(dst_box, a, a.fingerprint, "sender")
    report([dst.device, src.device])
    config = json.loads(input())
    Path(certifi.where()).write_text(config["cert"])
    os.environ["SSL_CERT_FILE"] = certifi.where()
    url = "https://relay:8443"
    counters = Counter()
    errors = Counter()
    busy = threading.Event()
    stop = threading.Event()

    def diagnose(_message, exc):
        frame = traceback.extract_tb(exc.__traceback__)[-1]
        code = getattr(exc, "sqlite_errorname", type(exc).__name__)
        errors[f"{code}@{Path(frame.filename).name}:{frame.lineno}"] += 1
        if code == "SQLITE_BUSY":
            busy.set()

    daemon._report = diagnose
    worker = threading.Thread(target=daemon.watch, args=(dst, url, config["token"], stop), daemon=True)

    def probe(api, index):
        baseline = counters["mail"]
        start = time.monotonic()
        mid = src.store.send("a", f"probe-{index}", str(uuid.uuid4()), target=dst_box)["message_id"]
        daemon.exchange(src, api)
        until(lambda: dst.store.history("b", after=index)["messages"])
        require(dst.store.read_message("b", mid)["message"]["body"] == f"probe-{index}", "Incorrect body")
        dst.store.ack("b", mid)

        def confirmed():
            daemon.exchange(src, api)
            return src.store.history("a", after=index)["messages"][0]["acked_at"]

        until(confirmed)
        return {"roundtrip_ms": int(1000 * (time.monotonic() - start)),
                "wss_hint": counters["mail"] > baseline, "events": dict(counters), "errors": dict(errors)}

    try:
        with client(url, config["sender"]) as api:
            for line in sys.stdin:
                command, arg = json.loads(line)
                if command == "stop":
                    break
                if command in ("wss", "ordered"):
                    report(handshakes("wss://relay:8443", config["token"], arg, ordered=command == "ordered"))
                elif command == "async":
                    report(asyncio.run(async_handshakes(config["token"], arg)))
                elif command == "start":
                    observe_events(lambda event: counters.update([event]))
                    worker.start()
                    report(until(lambda: counters["ready"] >= 1))
                elif command == "lock":
                    # Allow the post-subscription gap check to finish before blocking data_version.
                    time.sleep(1.5)
                    with sqlite3.connect(dst.store.path) as db:
                        db.execute("BEGIN EXCLUSIVE")
                        require(busy.wait(4), "Expected SQLite contention was not observed")
                    db.close()
                    report(dict(errors))
                elif command == "offline":
                    report(until(lambda: counters["closed"] > 0))
                elif command == "online":
                    report(until(lambda: counters["ready"] >= 2))
                elif command == "probe":
                    report(probe(api, arg))
                else:
                    raise ValueError(command)
    finally:
        stop.set()
        if worker.ident is not None:
            worker.join(10)
            require(not worker.is_alive(), "Sync failed to stop")


if __name__ == "__main__":
    observer()
