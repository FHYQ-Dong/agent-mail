"""Standalone synchronization client. Never expose relay credentials to MCP tools."""
import argparse
import json
import os
import sqlite3
import threading
import time
from pathlib import Path

import httpx

from agent_mail.local_store import Mailboxes
from agent_mail.sync import directory
from agent_mail.sync.crypto import Card, Device, identifier
from agent_mail.sync.replica import Replica


def client(url, token):
    base = httpx.URL(url)
    if not token or not base.host or base.userinfo or base.query or base.fragment or base.path != "/":
        raise ValueError("Expected a relay origin and AGENT_MAIL_TOKEN")
    if base.scheme != "https" and not (base.scheme == "http" and base.host in ("127.0.0.1", "::1")):
        raise ValueError("HTTPS required outside loopback")
    return httpx.Client(base_url=base, headers={"Authorization": "Bearer " + token},
                        timeout=15, trust_env=False, follow_redirects=False)


def retry_rejected(replica):
    with replica.store.reader() as db:
        rows = db.execute("SELECT * FROM sync_rejected").fetchall()
    for row in rows:
        try:
            replica.receive({"from": row["sender"], "to": replica.device,
                             "packet": row["packet"], "id": row["delivery"]})
        except (ValueError, sqlite3.IntegrityError):
            continue
        with replica.store.transaction() as db:
            db.execute("DELETE FROM sync_rejected WHERE sender=? AND delivery=?", (row["sender"], row["delivery"]))
    with replica.store.reader() as db:
        return db.execute("SELECT count(*) FROM sync_rejected").fetchone()[0]


def import_packet(replica, envelope, stats):
    try:
        fresh = replica.receive(envelope)
        if fresh is None:
            stats["deferred"] = stats.get("deferred", 0) + 1
            return False
        stats["received" if fresh else "duplicates"] += 1
    except (ValueError, sqlite3.IntegrityError):
        with replica.store.transaction() as db:
            db.execute("INSERT OR IGNORE INTO sync_rejected VALUES(?,?,?)",
                       (envelope["from"], envelope["id"], envelope["packet"]))
        stats["rejected"] += 1
    return True


def drain_deferred(replica, stats):
    with replica.store.reader() as db:
        rows = db.execute("""SELECT q.* FROM sync_deferred q JOIN sync_devices d ON d.device=q.sender
            WHERE q.expires<=? OR (d.enabled=1 AND d.received>=q.revision)
            ORDER BY q.rowid LIMIT 32""", (time.time(),)).fetchall()
    for row in rows:
        packet = {"from": row["sender"], "to": replica.device, "id": row["delivery"], "packet": row["packet"]}
        if import_packet(replica, packet, stats):
            with replica.store.transaction() as db:
                db.execute("DELETE FROM sync_deferred WHERE sender=? AND delivery=?",
                           (row["sender"], row["delivery"]))


def exchange(replica, api):
    me = api.get("/v1/me").raise_for_status().json()
    if (me["tenant"], me["device"]) != (replica.tenant, replica.device):
        raise ValueError("Relay credential does not match local device")
    stats = {"sent": 0, "received": 0, "duplicates": 0, "rejected": 0}
    failed = None
    for packet in replica.pending():
        try:
            api.post("/v1/messages", json=packet).raise_for_status()
        except httpx.HTTPStatusError as exc:
            failed = exc
            continue
        replica.submitted(packet["id"])
        stats["sent"] += 1
    for envelope in api.get("/v1/messages").raise_for_status().json()["messages"]:
        delivery = identifier(envelope["id"])
        import_packet(replica, envelope, stats)
        api.delete("/v1/messages/" + delivery).raise_for_status()
    drain_deferred(replica, stats)
    if failed:
        raise failed
    return stats


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--key", type=Path, help="DPAPI device key file (default: DATABASE.device)")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("init")
    sub.add_parser("export-device").add_argument("file", type=Path)
    for action in ("invite", "join", "pair-device", "offer", "accept"):
        devices = sub.add_parser(action)
        if action != "pair-device":
            devices.add_argument("--url", required=True, help="Expected relay origin")
        if action == "invite":
            devices.add_argument("--output", type=Path, required=True)
            devices.add_argument("--register", action="store_true", help="Enroll through a relay admin token")
        if action not in ("offer", "accept"):
            devices.add_argument("file", type=Path)
            devices.add_argument("--fingerprint", required=True)
        scope = devices.add_mutually_exclusive_group(required=True)
        scope.add_argument("--mailbox", action="append", default=[], help="UUID, title:NAME or tag:TAG (repeatable)")
        scope.add_argument("--all", action="store_true", help="Include all current and future local mailboxes")
    sub.add_parser("revoke-device").add_argument("device")
    unregister = sub.add_parser("unregister")
    unregister.add_argument("device")
    unregister.add_argument("--url", required=True)
    sub.add_parser("devices")
    sub.add_parser("members").add_argument("--url", required=True)
    sub.add_parser("mailboxes")
    name = sub.add_parser("name-device")
    name.add_argument("device")
    name.add_argument("label")
    export = sub.add_parser("export")
    export.add_argument("mailbox")
    export.add_argument("file", type=Path)
    pair = sub.add_parser("pair")
    pair.add_argument("mailbox")
    pair.add_argument("file", type=Path)
    pair.add_argument("--fingerprint", required=True)
    pair.add_argument("--alias", required=True)
    revoke = sub.add_parser("revoke")
    revoke.add_argument("mailbox")
    revoke.add_argument("remote")
    sub.add_parser("retry-rejected")
    sync = sub.add_parser("sync")
    sync.add_argument("url")
    sync.add_argument("--watch", action="store_true")
    args = parser.parse_args(argv)
    if not args.database.is_absolute():
        parser.error("Use an absolute database path")
    path = args.key or Path(str(args.database) + ".device")
    store = Mailboxes(args.database)
    if args.action == "init" and not path.exists():
        with store.reader() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='sync_owner'").fetchone():
                parser.error("Database already bound. Restore the original key.")
        Device.generate().save(path)
    replica = Replica(store, Device.load(path), args.tenant)
    if args.action in ("pair-device", "invite", "join", "offer", "accept") and args.mailbox:
        args.mailbox = directory.select_mailboxes(replica, args.mailbox)
    if args.action == "init":
        print("Device", replica.device)
    elif args.action in ("export", "export-device"):
        card = replica.device_card if args.action == "export-device" else replica.card(args.mailbox)
        with args.file.open("x", encoding="utf8") as output:
            json.dump(vars(card), output)
        print("Verify over a trusted channel:", card.fingerprint)
    elif args.action in ("offer", "accept"):
        from agent_mail.sync import handoff

        handoff.execute(replica, path, args)
    elif args.action in ("invite", "join", "unregister", "members"):
        from agent_mail.sync.invite import execute

        execute(replica, path, args)
    elif args.action == "pair-device":
        peer = Card(**json.loads(args.file.read_text(encoding="utf-8-sig")))
        directory.pair(replica, peer, args.fingerprint, args.mailbox, share_all=args.all)
        print("Paired device", peer.device)
    elif args.action == "revoke-device":
        directory.revoke(replica, args.device)
    elif args.action == "mailboxes":
        for entry in directory.local_mailboxes(replica):
            print(json.dumps(entry, ensure_ascii=False))
    elif args.action == "name-device":
        directory.name_device(replica, args.device, args.label)
    elif args.action == "devices":
        with store.reader() as db:
            for row in db.execute("""SELECT device,label,enabled,policy,revision,received FROM sync_devices
                                   LEFT JOIN sync_labels USING(device) ORDER BY label,device"""):
                print(json.dumps({**dict(row), "policy": json.loads(row["policy"])}, ensure_ascii=False))
    elif args.action == "pair":
        peer = Card(**json.loads(args.file.read_text(encoding="utf-8-sig")))
        replica.pair(args.mailbox, peer, args.fingerprint, args.alias)
        print("Paired", peer.box)
    elif args.action == "revoke":
        replica.revoke(args.mailbox, args.remote)
    elif args.action == "retry-rejected":
        print("Remaining in quarantine", retry_rejected(replica))
    elif args.watch:
        from agent_mail.sync.daemon import watch

        stop = threading.Event()
        try:
            watch(replica, args.url, os.environ.get("AGENT_MAIL_TOKEN"), stop)
        except KeyboardInterrupt:
            stop.set()
    else:
        with client(args.url, os.environ.get("AGENT_MAIL_TOKEN")) as api:
            print(json.dumps(exchange(replica, api)))


if __name__ == "__main__":
    main()
