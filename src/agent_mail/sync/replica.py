"""Opt-in per-mailbox pairing and an atomic outbox for the existing local store."""
import json
import time
import uuid

from agent_mail.sync import directory
from agent_mail.sync.crypto import Card, identifier


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS sync_owner(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), tenant TEXT, device TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS sync_peers(
        box TEXT PRIMARY KEY REFERENCES sessions(id), device TEXT, card TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS sync_links(
        local TEXT REFERENCES sessions(id), remote TEXT REFERENCES sync_peers(box),
        enabled INTEGER NOT NULL, PRIMARY KEY(local,remote))""")
    db.execute("""CREATE TABLE IF NOT EXISTS sync_out(
        message TEXT REFERENCES messages(id), kind TEXT, delivery TEXT UNIQUE, packet TEXT,
        sent INTEGER DEFAULT 0, PRIMARY KEY(message,kind))""")
    db.execute("""CREATE TABLE IF NOT EXISTS sync_seen(
        sender TEXT, delivery TEXT, PRIMARY KEY(sender,delivery))""")
    db.execute("""CREATE TABLE IF NOT EXISTS sync_rejected(
        sender TEXT, delivery TEXT, packet TEXT, PRIMARY KEY(sender,delivery))""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS sync_message AFTER INSERT ON messages
        WHEN EXISTS(SELECT 1 FROM sync_peers WHERE box=NEW.recipient)
        BEGIN
            SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM sync_links
                WHERE local=NEW.sender AND remote=NEW.recipient AND enabled=1)
                THEN RAISE(ABORT, 'Mailbox pair not authorized') END;
            SELECT CASE WHEN length(CAST(NEW.body AS BLOB))>16384
                THEN RAISE(ABORT, 'Remote body exceeds 16 KiB') END;
            INSERT INTO sync_out(message,kind) VALUES(NEW.id,'message');
        END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS sync_ack AFTER UPDATE OF acked_at ON messages
        WHEN OLD.acked_at IS NULL AND NEW.acked_at IS NOT NULL AND
            EXISTS(SELECT 1 FROM sync_peers WHERE box=NEW.sender)
        BEGIN
            INSERT INTO sync_out(message,kind) VALUES(NEW.id,'ack');
        END""")


class Replica:
    def __init__(self, store, device, tenant):
        self.store = store
        self.keys = device
        self.tenant = tenant
        self.device_card = device.card(tenant, directory.NIL)
        self.device = self.device_card.device
        with store.transaction() as db:
            install(db)
            directory.install(db)
            db.execute("INSERT OR IGNORE INTO sync_owner VALUES(1,?,?)", (tenant, self.device))
            if tuple(db.execute("SELECT tenant,device FROM sync_owner").fetchone()) != (tenant, self.device):
                raise ValueError("Database bound to another tenant or device")

    def card(self, box):
        with self.store.reader() as db:
            if not db.execute("""SELECT id FROM sessions WHERE id=? AND NOT EXISTS
                                  (SELECT 1 FROM sync_peers WHERE box=sessions.id)""", (box,)).fetchone():
                raise ValueError("Choose an existing local mailbox")
        return self.keys.card(self.tenant, box)

    def pair(self, local, card, fingerprint, alias):
        self.card(local)
        if card.box == directory.NIL or card.fingerprint != fingerprint or card.tenant != self.tenant or card.device == self.device:
            raise ValueError("Check pairing fingerprint, tenant and device")
        if not alias.strip():
            raise ValueError("Choose a local alias")
        with self.store.transaction() as db:
            peer = db.execute("SELECT card FROM sync_peers WHERE box=?", (card.box,)).fetchone()
            if peer and json.loads(peer[0]) != vars(card):
                raise ValueError("Mailbox already pinned to a different device")
            if not peer:
                if db.execute("SELECT 1 FROM sessions WHERE id=?", (card.box,)).fetchone():
                    raise ValueError("Cannot replace a local mailbox")
                db.execute("INSERT INTO sessions VALUES(?,?,?,'remote','[]')",
                           (card.box, "remote/" + card.box, alias.strip()))
                db.execute("INSERT INTO sync_peers VALUES(?,?,?)", (card.box, card.device, json.dumps(vars(card))))
            db.execute("DELETE FROM sync_auto WHERE local=? AND remote=?", (local, card.box))
            if db.execute("DELETE FROM sync_names WHERE box=?", (card.box,)).rowcount:
                db.execute("UPDATE sessions SET title=?,tags='[]' WHERE id=?", (alias.strip(), card.box))
            db.execute("INSERT OR REPLACE INTO sync_links VALUES(?,?,1)", (local, card.box))

    def revoke(self, local, remote):
        with self.store.transaction() as db:
            db.execute("DELETE FROM sync_auto WHERE local=? AND remote=?", (local, remote))
            if not db.execute("UPDATE sync_links SET enabled=0 WHERE local=? AND remote=?",
                              (local, remote)).rowcount:
                raise ValueError("Unknown link")
            db.execute("""UPDATE sync_out SET sent=-1 WHERE sent=0 AND message IN
                          (SELECT id FROM messages WHERE (sender=? AND recipient=?)
                           OR (sender=? AND recipient=?))""", (local, remote, remote, local))

    def pending(self):
        with self.store.transaction() as db:
            batch = directory.pending(self, db)
            rows = db.execute("""
                SELECT o.*,m.body,m.reply_to,l.local,p.card,d.revision FROM sync_out o
                JOIN messages m ON m.id=o.message
                JOIN sync_links l ON l.local=CASE WHEN o.kind='message' THEN m.sender ELSE m.recipient END
                    AND l.remote=CASE WHEN o.kind='message' THEN m.recipient ELSE m.sender END
                JOIN sync_peers p ON p.box=l.remote
                LEFT JOIN sync_auto a ON a.local=l.local AND a.remote=l.remote
                LEFT JOIN sync_devices d ON d.device=p.device AND d.enabled=1 AND a.remote IS NOT NULL
                WHERE o.sent=0 AND l.enabled=1 ORDER BY o.rowid LIMIT 32""").fetchall()
            for row in rows:
                dest = Card(**json.loads(row["card"]))
                delivery, packet = row["delivery"], row["packet"]
                if not packet:
                    delivery = str(uuid.uuid4())
                    source = self.keys.card(self.tenant, row["local"])
                    payload = {"kind": row["kind"], "mid": row["message"], "src": source.box,
                               "dst": dest.box, "expires": int(time.time()) + 7 * 86400}
                    if row["revision"] is not None:
                        payload["directory_revision"] = row["revision"]
                    if row["kind"] == "message":
                        payload.update(body=row["body"], reply=row["reply_to"])
                    packet = self.keys.seal(source, dest, delivery, payload)
                    if len(packet) > 131072:
                        raise ValueError("Encoded packet too large")
                    db.execute("UPDATE sync_out SET packet=?,delivery=? WHERE message=? AND kind=?",
                               (packet, delivery, row["message"], row["kind"]))
                batch.append({"to": dest.device, "id": delivery, "packet": packet})
            return batch[:32]

    def submitted(self, delivery):
        with self.store.transaction() as db:
            db.execute("UPDATE sync_devices SET packet=NULL,delivery=NULL WHERE delivery=?", (delivery,))
            db.execute("UPDATE sync_out SET sent=1,packet=NULL WHERE delivery=? AND sent=0", (delivery,))

    def receive(self, envelope):
        sender, delivery = envelope["from"], identifier(envelope["id"])
        if envelope["to"] != self.device or not isinstance(sender, str) or len(envelope["packet"]) > 131072:
            raise ValueError("Unexpected routing")
        with self.store.reader() as db:
            remote = db.execute("""SELECT card FROM sync_devices WHERE device=? AND enabled=1
                                UNION ALL SELECT card FROM sync_peers WHERE device=? LIMIT 1""",
                                (sender, sender)).fetchone()
        if not remote:
            raise ValueError("Unknown device")
        source = Card(**json.loads(remote[0]))
        # Device context authenticates routing. Check the encrypted mailbox pair separately.
        me = self.keys.card(self.tenant, str(uuid.UUID(int=0)))
        msg = self.keys.open(source, me, delivery, envelope["packet"])
        if not isinstance(msg, dict) or type(msg.get("expires")) is not int or msg["expires"] <= time.time():
            raise ValueError("Invalid or expired mail")
        if msg.get("kind") == "directory":
            return directory.accept(self, sender, msg)
        src, dst, mid = (identifier(msg.get(k)) for k in ("src", "dst", "mid"))
        with self.store.transaction() as db:
            revision = msg.get("directory_revision")
            if revision is not None:
                if type(revision) is not int or not 0 < revision < 2**63:
                    raise ValueError("Invalid directory dependency")
                if db.execute("""SELECT 1 FROM sync_devices WHERE device=? AND enabled=1 AND received<?
                            AND NOT EXISTS(SELECT 1 FROM sync_links WHERE local=? AND remote=? AND enabled=0)""",
                              (sender, revision, dst, src)).fetchone():
                    count = db.execute("SELECT count(*) FROM sync_deferred WHERE sender=?", (sender,)).fetchone()
                    if count[0] >= 256 or msg["expires"] > time.time() + 8 * 86400:
                        raise ValueError("Directory wait queue limit exceeded")
                    db.execute("INSERT OR IGNORE INTO sync_deferred VALUES(?,?,?,?,?)",
                               (sender, delivery, envelope["packet"], revision, msg["expires"]))
                    return None
            if not db.execute("""SELECT 1 FROM sync_links l JOIN sync_peers p ON p.box=l.remote
                                 WHERE l.local=? AND l.remote=? AND l.enabled=1 AND p.device=?""",
                              (dst, src, sender)).fetchone():
                raise ValueError("Not a paired mailbox")
            if not db.execute("INSERT OR IGNORE INTO sync_seen VALUES(?,?)", (sender, delivery)).rowcount:
                return False
            if msg.get("kind") == "ack":
                if not db.execute("""UPDATE messages SET fetched_at=COALESCE(fetched_at,CURRENT_TIMESTAMP),
                    acked_at=COALESCE(acked_at,CURRENT_TIMESTAMP) WHERE id=? AND sender=? AND recipient=?""",
                                  (mid, dst, src)).rowcount:
                    raise ValueError("Invalid receipt")
            elif msg.get("kind") == "message":
                body, reply = msg.get("body"), msg.get("reply")
                if not isinstance(body, str) or not body.strip() or len(body.encode()) > 16384:
                    raise ValueError("Invalid body")
                if reply is not None and not db.execute(
                    "SELECT 1 FROM messages WHERE id=? AND sender=? AND recipient=?",
                    (identifier(reply), dst, src)
                ).fetchone():
                    raise ValueError("Unmatched reply")
                db.execute("""INSERT INTO messages(id,sender,recipient,body,reply_to,request_id)
                              VALUES(?,?,?,?,?,?)""", (mid, src, dst, body, reply, delivery))
            else:
                raise ValueError("Unsupported message")
        return True
