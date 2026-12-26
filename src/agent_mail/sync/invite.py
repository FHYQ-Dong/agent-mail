"""Offline handoff of a pre-registered relay credential to a specific device."""
import hashlib
import json
import re
import secrets
import time
import uuid

from agent_mail.sync import directory
from agent_mail.sync.crypto import Card, identifier

KIND = "agent-mail-invite-v1"
LIFETIME = 600


def verify_peer(replica, peer, fingerprint):
    if (peer.box != directory.NIL or peer.tenant != replica.tenant or peer.device == replica.device
            or not secrets.compare_digest(peer.fingerprint, fingerprint)):
        raise ValueError("Verify peer device fingerprint and tenant")


def verify_registration(url, token, card):
    from agent_mail.sync.client import client

    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,256}", token):
        raise ValueError("Invalid relay token format")
    with client(url, token) as api:
        me = api.get("/v1/me").raise_for_status().json()
    if (me.get("tenant"), me.get("device")) != (card.tenant, card.device):
        raise ValueError("Relay credential does not belong to this device")


def membership(replica, url, admin, target, *, remove=False):
    from agent_mail.sync.client import client

    if not re.fullmatch(r"[0-9a-f]{32}", target) or target == replica.device:
        raise ValueError("Expected a different device identifier")
    verify_registration(url, admin, replica.device_card)
    with client(url, admin) as api:
        path = "/v1/devices/" + target
        if remove:
            api.delete(path).raise_for_status()
            return None
        token = f"am1_{replica.tenant}_{secrets.token_urlsafe(32)}"
        digest = hashlib.sha256(token.encode()).hexdigest()
        api.put(path, json={"digest": digest}).raise_for_status()
        return token


def issue(replica, peer, fingerprint, url, token):
    verify_peer(replica, peer, fingerprint)
    verify_registration(url, token, peer)
    delivery = str(uuid.uuid4())
    payload = {"kind": KIND, "url": url, "token": token, "expires": int(time.time()) + LIFETIME}
    packet = replica.keys.seal(replica.device_card, peer, delivery, payload)
    return {"sender": vars(replica.device_card), "id": delivery, "packet": packet}


def inspect_invite(replica, envelope, fingerprint, url):
    if not isinstance(envelope, dict) or set(envelope) != {"sender", "id", "packet"}:
        raise ValueError("Invalid invitation")
    try:
        peer = Card(**envelope["sender"])
    except TypeError as exc:
        raise ValueError("Invalid sender card") from exc
    verify_peer(replica, peer, fingerprint)
    delivery = identifier(envelope["id"])
    if not isinstance(envelope["packet"], str) or len(envelope["packet"]) > 8192:
        raise ValueError("Invalid invitation ciphertext")
    payload = replica.keys.open(peer, replica.device_card, delivery, envelope["packet"])
    now = time.time()
    if (not isinstance(payload, dict) or payload.get("kind") != KIND or payload.get("url") != url
            or type(payload.get("expires")) is not int or not now < payload["expires"] <= now + LIFETIME + 60):
        raise ValueError("Check invitation type, relay origin and expiration")
    verify_registration(url, payload.get("token"), replica.device_card)
    if payload["token"].startswith(f"am1_{replica.tenant}_"):
        from agent_mail.sync.client import client

        with client(url, payload["token"]) as api:
            api.post("/v1/activate").raise_for_status()
    return peer, payload["token"]


def execute(replica, key, args):
    from getpass import getpass

    if args.action == "members":
        from agent_mail.sync.client import client

        admin = getpass("Your relay admin token: ")
        verify_registration(args.url, admin, replica.device_card)
        with client(args.url, admin) as api:
            members = api.get("/v1/devices").raise_for_status().json()["members"]
        for entry in members:
            print(json.dumps({k: entry[k] for k in ("device", "state", "expires") if k in entry}))
        return
    if args.action == "unregister":
        membership(replica, args.url, getpass("Your relay admin token: "), args.device, remove=True)
        print("Removed dynamic relay registration. Local pairing remains independent.")
        return
    if args.file.stat().st_size > 16384:
        raise ValueError("Pairing file too large")
    data = json.loads(args.file.read_text(encoding="utf-8-sig"))
    if args.action == "invite":
        peer = Card(**data)
        verify_peer(replica, peer, args.fingerprint)
        policy = "*" if args.all else args.mailbox
        with replica.store.reader() as db:
            directory.local_entries(db, policy)
        out = args.output.open("x", encoding="utf8")
        try:
            with out:
                if args.register:
                    token = membership(replica, args.url, getpass("Your relay admin token: "), peer.device)
                else:
                    token = getpass("Relay token registered to the receiving device: ")
                envelope = issue(replica, peer, args.fingerprint, args.url, token)
                json.dump(envelope, out)
            directory.pair(replica, peer, args.fingerprint, args.mailbox, share_all=args.all)
        except Exception:
            args.output.unlink(missing_ok=True)
            raise
        print("Invitation valid for 10 minutes. Verify sender fingerprint independently:",
              replica.device_card.fingerprint)
    else:
        accept(replica, key, args, data, args.fingerprint)


def accept(replica, key, args, data, fingerprint):
    from agent_mail.sync import daemon

    if daemon.config_path(args.database).exists():
        raise ValueError("Existing automatic sync configuration. Use pair-device instead")
    peer, token = inspect_invite(replica, data, fingerprint, args.url)
    blob = daemon.prepare_config(args.database, key, replica.tenant, args.url, token)
    directory.pair(replica, peer, fingerprint, args.mailbox, share_all=args.all, invitation=data["id"],
                   publish=lambda: daemon.publish_config(args.database, blob, replace=False))
    print("Paired and enabled automatic sync with", peer.device)
