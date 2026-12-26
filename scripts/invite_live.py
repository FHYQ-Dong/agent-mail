"""Exercise both handoff commands, real Windows key storage and loopback relay registration."""
import argparse
import json
import secrets
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from agent_mail.local_store import Mailboxes
from agent_mail.sync import daemon, handoff
from agent_mail.sync.client import client, exchange, main
from agent_mail.sync.crypto import Device
from agent_mail.sync.replica import Replica
from worker.probe import serve


def online_pair(a, b, url, admin):
    ready = Event()
    codes = []

    def capture(label, value, **kwargs):
        if label.startswith("Temporary pairing code"):
            codes.append(value)
            ready.set()

    def invoke(replica, name, action):
        main([str(replica.store.path), "--tenant", "lab", action, "--url", url, "--mailbox", "title:" + name])

    with patch.object(handoff, "print", capture, create=True), patch("builtins.input", return_value="MATCH"), \
            patch.object(handoff, "getpass", lambda prompt: admin if "admin" in prompt else codes[0]), \
            patch.object(handoff, "WINDOW", 15), ThreadPoolExecutor(1) as pool:
        offered = pool.submit(invoke, a, "alice", "offer")
        if not ready.wait(5):
            offered.result(timeout=1)
            raise RuntimeError("Pairing code missing")
        with client(url, handoff.claim("lab", codes[0])) as restricted:
            for path in ("/v1/me", "/v1/devices", "/v1/messages"):
                if restricted.get(path).status_code != 401:
                    raise RuntimeError("Pairing code granted device access")
            invoke(b, "carol", "accept")
            offered.result(timeout=5)
            if restricted.put("/v1/pairing", json=vars(a.device_card)).status_code not in (404, 409):
                raise RuntimeError("Card substitution accepted")
    settings = daemon._read(b.store.path, daemon.config_path(b.store.path).read_bytes())
    with client(url, admin) as first, client(url, settings["token"]) as second:
        exchange(a, first)
        exchange(b, second)
        exchange(a, first)
        if not (a.store.search("carol")["sessions"] and b.store.search("alice")["sessions"]):
            raise RuntimeError("Online pairing discovery failed")
    print("PASS code pairing, scoped claim, DPAPI, bilateral discovery (simulated human approval)")


def run(root, workerd):
    def cli(database, *args):
        with patch.object(sys, "argv", ["agent-mail-sync", str(database), "--tenant", "lab", *map(str, args)]):
            main()

    def initialize(name):
        db = root / name
        cli(db, "init")
        replica = Replica(Mailboxes(db), Device.load(Path(str(db) + ".device")), "lab")
        replica.store.register(name, name)
        return replica

    a, b = initialize("alice"), initialize("bob")
    users = {secrets.token_urlsafe(32): {"tenant": "lab", "device": r.device} for r in (a, b)}
    ta, tb = users
    users[ta]["admin"] = True
    del users[tb]
    public = root / "recipient.json"
    invitation = root / "invite.json"
    cli(b.store.path, "export-device", public)
    with serve(users, workerd) as url:
        issue = ("invite", public, "--output", invitation, "--fingerprint", b.device_card.fingerprint,
                 "--url", url, "--mailbox", "title:alice")
        with patch("getpass.getpass", return_value=ta):
            try:
                cli(a.store.path, *issue)
            except ValueError as exc:
                if "credential does not belong" not in str(exc):
                    raise
            else:
                raise RuntimeError("Accepted wrong device credential")
        with patch("getpass.getpass", return_value=ta):
            cli(a.store.path, *issue, "--register")
        if ta in json.dumps(json.loads(invitation.read_text())):
            raise RuntimeError("Plaintext credential")
        join = ("join", invitation, "--fingerprint", a.device_card.fingerprint, "--url", url,
                "--mailbox", "title:bob")
        cli(b.store.path, *join)
        cli(b.store.path, "name-device", a.device, "workstation")
        config = daemon.config_path(b.store.path)
        blob = config.read_bytes()
        try:
            cli(b.store.path, *join)
        except ValueError as exc:
            if "Existing automatic sync" not in str(exc):
                raise
        else:
            raise RuntimeError("Overwrote existing sync config")
        settings = daemon._read(b.store.path, blob)
        if settings["token"] in invitation.read_text() or settings["token"] == ta:
            raise RuntimeError("Credential isolation failure")
        if config.read_bytes() != blob or not settings["token"].startswith("am1_lab_"):
            raise RuntimeError("Wrong sync configuration")
        with client(url, ta) as first, client(settings["url"], settings["token"]) as second:
            exchange(a, first)
            exchange(b, second)
            exchange(a, first)
            if not (a.store.search("bob")["sessions"] and b.store.search("workstation")["sessions"]):
                raise RuntimeError("Missing directories")
            with patch("getpass.getpass", return_value=ta):
                cli(a.store.path, "unregister", b.device, "--url", url)
            if second.get("/v1/me").status_code != 401:
                raise RuntimeError("Unregister failed")
        print("PASS automatic enrollment and removal, encrypted invitation, relay identity, DPAPI config, no overwrite, bilateral discovery")
        online_pair(a, initialize("carol"), url, ta)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workerd", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp), parser.parse_args().workerd)
