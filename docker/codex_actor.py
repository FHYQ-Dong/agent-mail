"""Run two stock Codex App Servers against independent loopback model fixtures."""
import json
import os
import secrets
import subprocess
import sys
import threading
from collections import Counter
from pathlib import Path


def run_codex(actor_class, stack):
    run_pair(actor_class, stack, "Codex")


def run_pair(actor_class, stack, client):
    devices = {name: actor_class(name, stack) for name in ("alice", "bob")}
    relay = actor_class("relay", stack)
    identity = {name: device.receive() for name, device in devices.items()}
    tokens = {name: secrets.token_urlsafe(32) for name in devices}
    relay.send({tokens[name]: {"tenant": "codexlab", "device": details["device"]}
                for name, details in identity.items()})
    cert = relay.receive()
    for name, actor in devices.items():
        peer = "bob" if name == "alice" else "alice"
        actor.send({"peer": identity[peer], "token": tokens[name], "cert": cert})
    for actor in devices.values():
        if actor.receive() != "ready":
            raise RuntimeError("Device setup failed")
    for action in ("watch", "start", "discover", "arm", "ask", "verify"):
        selected = ("alice",) if action == "ask" and client != "Claude Code" else ("alice", "bob")
        for name in selected:
            devices[name].send([action, None])
        for name in selected:
            result = devices[name].receive()
            if action == "verify":
                print(name, result, flush=True)
            elif result is not True:
                raise RuntimeError(f"Unexpected result for {action}")
        print("PASS", action, flush=True)
    for actor in devices.values():
        actor.stop()
    print(f"PASS stock Linux {client} pair over workerd, isolated model fixtures", flush=True)


def device(name, endpoint=None, executable="claude"):
    import certifi
    from node import observe_events, report, test_replica, until

    from agent_mail.sync import directory
    from agent_mail.sync.crypto import Card
    from agent_mail.sync.daemon import watch

    os.umask(0o077)
    if any(key in os.environ for key in ("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_THREAD_ID")):
        raise RuntimeError("Unexpected credentials or thread binding")
    Path(os.environ["CODEX_HOME"]).mkdir(parents=True, exist_ok=True)
    if endpoint is None:
        from codex_pair import endpoint

        version = subprocess.check_output(["codex", "--version"], text=True).strip()
        if version != "codex-cli 0.180.0":
            raise RuntimeError("Unexpected stock CLI version")
    else:
        version = subprocess.check_output([executable, "--version"], text=True).strip()
    replica = test_replica("codexlab")
    report({"device": replica.device, "card": vars(replica.device_card), "pin": replica.device_card.fingerprint})
    config = json.loads(input())
    peer = config["peer"]
    directory.pair(replica, Card(**peer["card"]), peer["pin"], share_all=True)
    Path(certifi.where()).write_text(config["cert"])
    os.environ["SSL_CERT_FILE"] = certifi.where()
    events = Counter()
    observe_events(lambda event: events.update([event]))
    stop = threading.Event()
    worker = threading.Thread(target=watch, args=(replica, "https://relay:8443", config["token"], stop),
                              daemon=True)
    report("ready")
    if json.loads(input())[0] != "watch":
        raise RuntimeError("Expected watch command")
    worker.start()
    try:
        report(until(lambda: events["ready"] > 0))
        with endpoint(replica, name) as handle:
            baseline = None
            for line in sys.stdin:
                action, _ = json.loads(line)
                if action == "stop":
                    break
                if action == "arm":
                    baseline = events["mail"]
                    report(True)
                elif action == "verify":
                    result = handle.verify()
                    until(lambda baseline=baseline: events["mail"] >= baseline + 2)

                    def drained():
                        with replica.store.reader() as db:
                            return (not db.execute("SELECT 1 FROM sync_out WHERE sent<>1").fetchone()
                                    and not db.execute("SELECT 1 FROM sync_rejected").fetchone()
                                    and not db.execute("SELECT 1 FROM sync_deferred").fetchone())

                    until(drained)
                    report({**result, "version": version, "mail_after_arm": events["mail"] - baseline})
                elif action in ("start", "discover", "ask"):
                    report(getattr(handle, action)())
                else:
                    raise ValueError("Unknown lab command")
    finally:
        stop.set()
        worker.join(10)
        if worker.is_alive():
            raise TimeoutError("Sync did not stop")


if __name__ == "__main__":
    device(sys.argv[1])
