"""Persistent local inboxes. One database per trusted local environment."""
import json
import sqlite3
import uuid
from contextlib import contextmanager

from agent_mail import events


class Mailboxes:
    def __init__(self, path):
        self.path = path
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS sessions(
                id TEXT PRIMARY KEY, thread TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL, project TEXT NOT NULL, tags TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS messages(
                seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL,
                sender TEXT NOT NULL REFERENCES sessions(id),
                recipient TEXT NOT NULL REFERENCES sessions(id),
                body TEXT NOT NULL, reply_to TEXT REFERENCES messages(id),
                request_id TEXT NOT NULL, stored_at TEXT DEFAULT CURRENT_TIMESTAMP,
                fetched_at TEXT, acked_at TEXT, UNIQUE(sender, request_id))""")
            db.execute("CREATE INDEX IF NOT EXISTS incoming ON messages(recipient,seq)")
            db.execute("CREATE INDEX IF NOT EXISTS outgoing ON messages(sender,seq)")
            db.execute("""CREATE TABLE IF NOT EXISTS mail_anchors(
                owner TEXT NOT NULL REFERENCES sessions(id),
                message TEXT NOT NULL REFERENCES messages(id),
                turn TEXT NOT NULL, PRIMARY KEY(owner,message))""")
            events.install(db)

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    @staticmethod
    def identity(db, thread):
        row = db.execute("SELECT id FROM sessions WHERE thread=?", (thread,)).fetchone()
        if row is None:
            raise ValueError("Call register_session first")
        return row["id"]

    @contextmanager
    def reader(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            yield db
        finally:
            db.close()

    def register(self, thread, title, project="", tags=()):
        if not title.strip():
            raise ValueError("Missing title")
        with self.transaction() as db:
            db.execute("""INSERT INTO sessions VALUES(?,?,?,?,?)
                ON CONFLICT(thread) DO UPDATE SET title=excluded.title,
                project=excluded.project,tags=excluded.tags""",
                (str(uuid.uuid4()), thread, title.strip(), project, json.dumps(tags)))
            return {"mailbox_id": self.identity(db, thread)}

    def search(self, query=""):
        with self.transaction() as db:
            results = []
            sql = "SELECT id AS mailbox_id,title,project,tags FROM sessions"
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='sync_links'").fetchone():
                sql += """ WHERE NOT EXISTS(SELECT 1 FROM sync_peers WHERE box=sessions.id)
                    OR EXISTS(SELECT 1 FROM sync_links WHERE remote=sessions.id AND enabled=1)"""
            for row in db.execute(sql + " ORDER BY title,id"):
                entry = dict(row)
                entry["tags"] = json.loads(entry["tags"])
                fields = [entry["title"], entry["project"], *entry["tags"]]
                if any(query.casefold() in value.casefold() for value in fields):
                    results.append(entry)
            return {"sessions": results}

    def send(self, thread, body, request_id, *, target=None, reply_to=None):
        if not body.strip() or not request_id.strip():
            raise ValueError("Missing body or request_id")
        with self.transaction() as db:
            sender = self.identity(db, thread)
            if reply_to is not None:
                row = db.execute("SELECT sender FROM messages WHERE id=? AND recipient=?",
                                 (reply_to, sender)).fetchone()
                if not row:
                    raise ValueError("No such message in your inbox")
                target = row["sender"]
            if not db.execute("SELECT 1 FROM sessions WHERE id=?", (target,)).fetchone():
                raise ValueError("Unknown mailbox_id. Use list_sessions to resolve a recipient")
            old = db.execute("""SELECT id,recipient,body,reply_to FROM messages
                                WHERE sender=? AND request_id=?""", (sender, request_id)).fetchone()
            if old:
                if tuple(old)[1:] != (target, body, reply_to):
                    raise ValueError("request_id already used for different content")
                return {"message_id": old["id"], "duplicate": True}
            mid = str(uuid.uuid4())
            db.execute("""INSERT INTO messages(id,sender,recipient,body,reply_to,request_id)
                          VALUES(?,?,?,?,?,?)""", (mid, sender, target, body, reply_to, request_id))
            return {"message_id": mid, "duplicate": False}

    def timeline(self, thread, title, turn, after=0, limit=100):
        """Attach a display position once per mailbox, preserving explicit registrations."""
        if not title.strip() or not turn.strip() or after < 0 or not 1 <= limit <= 100:
            raise ValueError("Invalid mail timeline parameters")
        with self.transaction() as db:
            db.execute("""INSERT INTO sessions(id,thread,title,project,tags) VALUES(?,?,?,'','[]')
                          ON CONFLICT(thread) DO NOTHING""", (str(uuid.uuid4()), thread, title.strip()))
            owner = self.identity(db, thread)
            db.execute("""INSERT OR IGNORE INTO mail_anchors(owner,message,turn)
                          SELECT ?,id,? FROM messages
                          WHERE (sender=? OR recipient=?) AND seq>? ORDER BY seq LIMIT ?""",
                       (owner, turn, owner, owner, after, limit))
            rows = db.execute("""
                SELECT m.seq,m.id,m.body,m.reply_to,m.stored_at,m.acked_at,a.turn,
                       CASE WHEN m.sender=:owner THEN 'outgoing' ELSE 'incoming' END AS direction,
                       peer.id AS peer_id,peer.title AS peer_title
                FROM mail_anchors a JOIN messages m ON a.message=m.id
                JOIN sessions peer ON peer.id=CASE WHEN m.sender=:owner THEN m.recipient ELSE m.sender END
                WHERE a.owner=:owner AND m.seq>:after ORDER BY m.seq LIMIT :limit
            """, {"owner":owner,"after":after,"limit":limit})
            return {"mailbox_id": owner, "messages": [dict(row) for row in rows],
                    "cursor": events.head(db, owner)}

    def history(self, thread, after=0, limit=20):
        """Read both directions without fetching or acknowledging incoming mail."""
        if not 1 <= limit <= 100 or after < 0:
            raise ValueError("Expected limit 1..100 and after >= 0")
        with self.reader() as db:
            owner = self.identity(db, thread)
            rows = db.execute("""
                SELECT m.seq,m.id,m.body,m.reply_to,m.stored_at,m.fetched_at,m.acked_at,
                       m.sender,m.recipient,
                       CASE WHEN m.sender=:owner THEN 'outgoing' ELSE 'incoming' END AS direction,
                       peer.id AS peer_id,peer.title AS peer_title,peer.project AS peer_project
                FROM messages m JOIN sessions peer
                  ON peer.id=CASE WHEN m.sender=:owner THEN m.recipient ELSE m.sender END
                WHERE (m.sender=:owner OR m.recipient=:owner) AND m.seq>:after
                ORDER BY m.seq LIMIT :limit
            """, {"owner": owner, "after": after, "limit": limit})
            return {"messages": [dict(row) for row in rows]}

    def read_message(self, thread, mid):
        """Fetch exactly one message, including a previously processed delivery."""
        with self.transaction() as db:
            owner = self.identity(db, thread)
            changed = db.execute("""UPDATE messages
                                    SET fetched_at=COALESCE(fetched_at,CURRENT_TIMESTAMP)
                                    WHERE id=? AND recipient=?""", (mid, owner))
            if not changed.rowcount:
                raise ValueError("No such message in your inbox")
            row = db.execute("""SELECT m.*,s.title AS sender_title,s.project AS sender_project
                                FROM messages m JOIN sessions s ON m.sender=s.id
                                WHERE m.id=? AND m.recipient=?""", (mid, owner)).fetchone()
            return {"message": dict(row)}

    def inbox(self, thread, after=0, limit=20, include_acked=False):
        if not 1 <= limit <= 100 or after < 0:
            raise ValueError("Expected limit 1..100 and after >= 0")
        with self.transaction() as db:
            owner = self.identity(db, thread)
            sql = """SELECT m.*,s.title AS sender_title,s.project AS sender_project
                     FROM messages m JOIN sessions s ON m.sender=s.id
                     WHERE m.recipient=? AND m.seq>? AND (? OR m.acked_at IS NULL)
                     ORDER BY m.seq LIMIT ?"""
            values = (owner, after, include_acked, limit)
            rows = db.execute(sql, values).fetchall()
            db.executemany("""UPDATE messages SET fetched_at=COALESCE(fetched_at,CURRENT_TIMESTAMP)
                              WHERE seq=? AND fetched_at IS NULL""", [(r["seq"],) for r in rows])
            return {"messages": [dict(r) for r in db.execute(sql, values)]}

    def ack(self, thread, mid):
        with self.transaction() as db:
            owner = self.identity(db, thread)
            changed = db.execute("""UPDATE messages SET acked_at=COALESCE(acked_at,CURRENT_TIMESTAMP)
                                    WHERE id=? AND recipient=? AND fetched_at IS NOT NULL""", (mid, owner))
            if not changed.rowcount:
                raise ValueError("Read the message in your own inbox before acknowledging")
            return {"message_id": mid, "acked": True}
