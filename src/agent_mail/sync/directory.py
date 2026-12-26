"""Authenticated directory snapshots. Manual grants and denials take precedence."""
import hashlib
import json
import time
import uuid
from dataclasses import replace

from agent_mail.sync.crypto import Card, encode, identifier

NIL = str(uuid.UUID(int=0))
DAY = 86400


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS sync_labels(
        device TEXT PRIMARY KEY REFERENCES sync_devices(device), label TEXT, normalized TEXT UNIQUE)""")
    db.execute("""CREATE TABLE IF NOT EXISTS sync_deferred(
        sender TEXT, delivery TEXT, packet TEXT, revision INTEGER, expires INTEGER,
        PRIMARY KEY(sender,delivery))""")
    db.execute("""CREATE TABLE IF NOT EXISTS sync_devices(
        device TEXT PRIMARY KEY, card TEXT, policy TEXT, enabled INTEGER,
        revision INTEGER DEFAULT 0, received INTEGER DEFAULT 0,
        digest TEXT, refresh INTEGER, delivery TEXT UNIQUE, packet TEXT,
        advertised TEXT DEFAULT '[]')""")
    db.execute("""CREATE TABLE IF NOT EXISTS sync_auto(
        local TEXT, remote TEXT, PRIMARY KEY(local,remote))""")
    db.execute("CREATE TABLE IF NOT EXISTS sync_names(box TEXT PRIMARY KEY)")


def local_mailboxes(replica):
    with replica.store.reader() as db:
        rows = db.execute("""SELECT id,title,project,tags FROM sessions WHERE NOT EXISTS
            (SELECT 1 FROM sync_peers WHERE box=sessions.id) ORDER BY title,id""").fetchall()
    return [{**dict(row), "tags": json.loads(row["tags"])} for row in rows]


def select_mailboxes(replica, selectors):
    """Resolve only current, local registrations. Never choose between duplicate names."""
    boxes = local_mailboxes(replica)
    chosen = set()
    for selector in selectors:
        kind, sep, value = selector.partition(":")
        if not sep:
            box = identifier(selector)
            if not any(item["id"] == box for item in boxes):
                raise ValueError("Select local mailboxes only")
            chosen.add(box)
            continue
        if not value.strip() or kind not in ("title", "tag"):
            raise ValueError("Expected a mailbox UUID, title:NAME or tag:TAG")
        matches = [item["id"] for item in boxes
                   if (item["title"] == value if kind == "title" else value in item["tags"])]
        if not matches:
            raise ValueError("No matching local mailbox")
        if kind == "title" and len(matches) > 1:
            raise ValueError("Duplicate title. Select by UUID: " + ", ".join(matches))
        chosen.update(matches)
    return sorted(chosen)


def remote_project(db, device):
    row = db.execute("SELECT label FROM sync_labels WHERE device=?", (device,)).fetchone()
    return f"remote:{row[0]} [{device}]" if row else "remote:" + device


def name_device(replica, device, label):
    label = label.strip()
    if not label or len(label) > 64 or not label.isprintable():
        raise ValueError("Choose a printable device name of 1 to 64 characters")
    with replica.store.transaction() as db:
        if not db.execute("SELECT 1 FROM sync_devices WHERE device=?", (device,)).fetchone():
            raise ValueError("Unknown paired device")
        normalized = label.casefold()
        if db.execute("SELECT 1 FROM sync_labels WHERE normalized=? AND device<>?", (normalized, device)).fetchone():
            raise ValueError("Device name already in use")
        db.execute("""INSERT INTO sync_labels VALUES(?,?,?) ON CONFLICT(device)
            DO UPDATE SET label=excluded.label,normalized=excluded.normalized""", (device, label, normalized))
        db.execute("UPDATE sessions SET project=? WHERE id IN (SELECT box FROM sync_peers WHERE device=?)",
                   (remote_project(db, device), device))


def local_entries(db, policy):
    entries = []
    for row in db.execute("""SELECT id,title,tags FROM sessions WHERE NOT EXISTS
            (SELECT 1 FROM sync_peers WHERE box=sessions.id) ORDER BY id"""):
        if policy == "*" or row["id"] in policy:
            entries.append({"box": row["id"], "title": row["title"], "tags": json.loads(row["tags"])})
    validate(entries)
    if policy != "*" and {e["box"] for e in entries} != set(policy):
        raise ValueError("Select local mailboxes only")
    return entries


def validate(entries):
    if not isinstance(entries, list) or len(entries) > 256 or len(encode(entries)) > 90000:
        raise ValueError("Directory exceeds 256 entries or 90000 bytes")
    seen = {NIL}
    for item in entries:
        if not isinstance(item, dict) or set(item) != {"box", "title", "tags"}:
            raise ValueError("Invalid directory entry")
        box = identifier(item["box"])
        if (box in seen or not isinstance(item["title"], str) or not item["title"].strip()
                or not isinstance(item["tags"], list) or not all(isinstance(t, str) for t in item["tags"])):
            raise ValueError("Invalid directory metadata")
        seen.add(box)


def reconcile(db, device, entries, boxes):
    # Remove only grants derived from this device's previous snapshot.
    db.execute("""DELETE FROM sync_links WHERE (local,remote) IN
        (SELECT local,remote FROM sync_auto JOIN sync_peers ON remote=box WHERE device=?)""", (device,))
    db.execute("DELETE FROM sync_auto WHERE remote IN (SELECT box FROM sync_peers WHERE device=?)", (device,))
    for item in entries:
        for box in boxes:
            pair = (item["box"], box)
            if db.execute("INSERT OR IGNORE INTO sync_links VALUES(?,?,1)", pair).rowcount:
                db.execute("INSERT INTO sync_auto VALUES(?,?)", pair)
    db.execute("""UPDATE sync_out SET sent=-1 WHERE sent=0 AND NOT EXISTS(
        SELECT 1 FROM messages m JOIN sync_links l ON l.enabled=1
        AND l.local=CASE WHEN sync_out.kind='message' THEN m.sender ELSE m.recipient END
        AND l.remote=CASE WHEN sync_out.kind='message' THEN m.recipient ELSE m.sender END
        WHERE m.id=sync_out.message)""")


def pair(replica, card, fingerprint, boxes=(), *, share_all=False, invitation=None, publish=None):
    if (card.box != NIL or card.device == replica.device or card.tenant != replica.tenant
            or card.fingerprint != fingerprint or bool(boxes) == share_all):
        raise ValueError("Verify device card, fingerprint and sharing scope")
    policy = "*" if share_all else sorted(set(boxes))
    with replica.store.transaction() as db:
        local_entries(db, policy)
        if invitation is not None:
            db.execute("CREATE TABLE IF NOT EXISTS sync_invites(id TEXT PRIMARY KEY)")
            if not db.execute("INSERT OR IGNORE INTO sync_invites VALUES(?)", (identifier(invitation),)).rowcount:
                raise ValueError("Invitation already used")
            if db.execute("SELECT 1 FROM sync_devices WHERE device=?", (card.device,)).fetchone():
                raise ValueError("Known device. Manage existing trust with pair-device")
        db.execute("""INSERT INTO sync_devices(device,card,policy,enabled) VALUES(?,?,?,1)
            ON CONFLICT(device) DO UPDATE SET policy=excluded.policy,enabled=1,digest=NULL""",
                   (card.device, json.dumps(vars(card)), json.dumps(policy)))
        pending(replica, db)
        if publish is not None:
            publish()


def revoke(replica, device):
    with replica.store.transaction() as db:
        db.execute("DELETE FROM sync_deferred WHERE sender=?", (device,))
        if not db.execute("""UPDATE sync_devices SET enabled=0,delivery=NULL,packet=NULL,
                advertised='[]' WHERE device=?""", (device,)).rowcount:
            raise ValueError("Unknown device")
        db.execute("UPDATE sync_links SET enabled=0 WHERE remote IN (SELECT box FROM sync_peers WHERE device=?)",
                   (device,))
        reconcile(db, device, [], [])


def pending(replica, db):
    batch = []
    now = int(time.time())
    for row in db.execute("SELECT * FROM sync_devices WHERE enabled=1").fetchall():
        try:
            entries = local_entries(db, json.loads(row["policy"]))
        except ValueError:
            # An expanding scope must not stall other peers or publish a partial list.
            db.execute("""UPDATE sync_devices SET enabled=-1,packet=NULL,delivery=NULL
                        WHERE device=?""", (row["device"],))
            reconcile(db, row["device"], [], [])
            continue
        digest = hashlib.sha256(encode(entries)).hexdigest()
        delivery, packet = row["delivery"], row["packet"]
        if digest != row["digest"] or now >= row["refresh"]:
            delivery = str(uuid.uuid4())
            payload = {"kind": "directory", "entries": entries, "revision": row["revision"] + 1, "expires": now + 7 * DAY}
            packet = replica.keys.seal(replica.device_card, Card(**json.loads(row["card"])), delivery, payload)
            db.execute("""UPDATE sync_devices SET delivery=?,packet=?,digest=?,refresh=?,revision=revision+1
                WHERE device=?""", (delivery, packet, digest, now + 3 * DAY, row["device"]))
            reconcile(db, row["device"], entries, json.loads(row["advertised"]))
        if packet:
            batch.append({"to": row["device"], "id": delivery, "packet": packet})
    return batch


def accept(replica, sender, msg):
    revision, entries = msg.get("revision"), msg.get("entries")
    if type(revision) is not int or not 0 < revision < 2**63:
        raise ValueError("Invalid revision")
    validate(entries)
    with replica.store.transaction() as db:
        row = db.execute("SELECT * FROM sync_devices WHERE device=? AND enabled=1", (sender,)).fetchone()
        if not row:
            raise ValueError("Device directory not authorized")
        if revision <= row["received"]:
            return False
        peer = Card(**json.loads(row["card"]))
        boxes = []
        for item in entries:
            box = item["box"]
            boxes.append(box)
            pinned = db.execute("SELECT device FROM sync_peers WHERE box=?", (box,)).fetchone()
            if pinned and pinned[0] != sender:
                raise ValueError("Mailbox already pinned")
            if not pinned:
                if db.execute("SELECT 1 FROM sessions WHERE id=?", (box,)).fetchone():
                    raise ValueError("Cannot replace local mailbox")
                db.execute("INSERT INTO sessions VALUES(?,?,?,?,?)",
                           (box, "remote/" + box, item["title"], remote_project(db, sender), json.dumps(item["tags"])))
                db.execute("INSERT INTO sync_peers VALUES(?,?,?)", (box, sender, json.dumps(vars(replace(peer, box=box)))))
                db.execute("INSERT INTO sync_names VALUES(?)", (box,))
            else:
                db.execute("""UPDATE sessions SET title=?,tags=? WHERE id=? AND id IN (SELECT box FROM sync_names)
                            AND (title<>? OR tags<>?)""",
                           (item["title"], json.dumps(item["tags"]), box, item["title"], json.dumps(item["tags"])))
        db.execute("UPDATE sync_devices SET received=?,advertised=? WHERE device=?",
                   (revision, json.dumps(boxes), sender))
        reconcile(db, sender, local_entries(db, json.loads(row["policy"])), boxes)
    return True
