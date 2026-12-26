"""Short-lived public card exchange. Device trust requires human fingerprint comparison."""
import hashlib
import re
import secrets
import time
from getpass import getpass

from agent_mail.sync import daemon, directory, invite
from agent_mail.sync.client import client
from agent_mail.sync.crypto import Card

WINDOW = 300


def claim(tenant, code):
    if not re.fullmatch(r"[A-Za-z0-9_-]{22}", code):
        raise ValueError("Invalid pairing code")
    return f"join1_{tenant}_{code}"


def check(replica, peer):
    invite.verify_peer(replica, peer, peer.fingerprint)
    with replica.store.reader() as db:
        if db.execute("SELECT 1 FROM sync_devices WHERE device=?", (peer.device,)).fetchone():
            raise ValueError("Already known device. Review existing pairing first")
    print("Other device fingerprint:", peer.fingerprint, flush=True)
    if input("Compare with the other screen. Type MATCH only after verifying the full fingerprint: ") != "MATCH":
        raise ValueError("Device not approved")


def wait_for(api, path, field):
    deadline = time.monotonic() + WINDOW
    delay = 1
    while time.monotonic() < deadline:
        data = api.get(path).raise_for_status().json()
        if data.get(field):
            return data[field]
        time.sleep(delay)
        delay = min(5, delay + 1)
    raise TimeoutError("Pairing window expired")


def offer(replica, args):
    admin = getpass("Your relay admin token: ")
    invite.verify_registration(args.url, admin, replica.device_card)
    code = secrets.token_urlsafe(16)
    token = claim(replica.tenant, code)
    path = "/v1/pairings/" + hashlib.sha256(token.encode()).hexdigest()
    with client(args.url, admin) as api:
        api.put(path, json={}).raise_for_status()
        print("Temporary pairing code (5 min):", code, flush=True)
        peer = Card(**wait_for(api, path, "card"))
        check(replica, peer)
        # Recheck the slot after a potentially long manual confirmation.
        if api.get(path).raise_for_status().json()["card"] != vars(peer):
            raise ValueError("Pairing request changed")
        credential = invite.membership(replica, args.url, admin, peer.device)
        envelope = invite.issue(replica, peer, peer.fingerprint, args.url, credential)
        api.put(path, json=envelope).raise_for_status()
        directory.pair(replica, peer, peer.fingerprint, args.mailbox, share_all=args.all)
        print("Invitation published. Confirm on the receiving device.", peer.device)


def receive(replica, key, args):
    if daemon.config_path(args.database).exists():
        raise ValueError("Automatic sync already configured. Use pair-device instead")
    code = getpass("Temporary pairing code: ").strip()
    with client(args.url, claim(replica.tenant, code)) as api:
        api.put("/v1/pairing", json=vars(replica.device_card)).raise_for_status()
        envelope = wait_for(api, "/v1/pairing", "envelope")
    peer = Card(**envelope["sender"])
    check(replica, peer)
    invite.accept(replica, key, args, envelope, peer.fingerprint)


def execute(replica, key, args):
    with replica.store.reader() as db:
        directory.local_entries(db, "*" if args.all else args.mailbox)
    print("This device fingerprint:", replica.device_card.fingerprint, flush=True)
    if args.action == "offer":
        offer(replica, args)
    else:
        receive(replica, key, args)
