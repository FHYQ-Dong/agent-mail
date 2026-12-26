"""Durable wake-up delivery for a host that owns a connected Codex thread."""
import time
import uuid


class WakeLeases:
    def __init__(self, store, *, clock=time.time, lease=60, remind_after=1800):
        if lease <= 0 or remind_after <= 0:
            raise ValueError("Expected positive lease and reminder durations")
        self.store = store
        self.clock = clock
        self.lease = lease
        self.remind_after = remind_after
        with store.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS wakeups(
                message_id TEXT PRIMARY KEY REFERENCES messages(id),
                ticket TEXT, eligible_at REAL NOT NULL, accepted_at REAL,
                attempts INTEGER NOT NULL)""")

    def claim(self, thread):
        """Lease one pending notification. Never fetch or acknowledge the body."""
        with self.store.transaction() as db:
            now = self.clock()
            owner = self.store.identity(db, thread)
            row = db.execute("""
                SELECT m.id FROM messages m LEFT JOIN wakeups w ON m.id=w.message_id
                WHERE m.recipient=? AND m.acked_at IS NULL
                  AND (w.message_id IS NULL OR w.eligible_at<=?)
                ORDER BY m.seq LIMIT 1
            """, (owner, now)).fetchone()
            if row is None:
                return None
            ticket = str(uuid.uuid4())
            db.execute("""INSERT INTO wakeups(message_id,ticket,eligible_at,attempts)
                          VALUES(?,?,?,1)
                          ON CONFLICT(message_id) DO UPDATE SET
                            ticket=excluded.ticket,eligible_at=excluded.eligible_at,
                            attempts=wakeups.attempts+1""", (row["id"], ticket, now + self.lease))
            return row["id"], ticket

    def accepted(self, mid, ticket, *, thread=None):
        with self.store.transaction() as db:
            if thread is not None:
                owner = self.store.identity(db, thread)
                if not db.execute("SELECT 1 FROM messages WHERE id=? AND recipient=?",
                                  (mid, owner)).fetchone():
                    raise ValueError("Not your notification")
            now = self.clock()
            result = db.execute("""UPDATE wakeups SET ticket=NULL,accepted_at=?,eligible_at=?
                                   WHERE message_id=? AND ticket=?""",
                                (now, now + self.remind_after, mid, ticket))
            if result.rowcount != 1:
                raise RuntimeError("Wake-up lease lost")

    def due_threads(self, threads):
        with self.store.reader() as db:
            return [t for t in threads if self._pending(db, self.store.identity(db, t))]

    def _pending(self, db, owner):
        return db.execute("""
            SELECT 1 FROM messages m LEFT JOIN wakeups w ON m.id=w.message_id
            WHERE m.recipient=? AND m.acked_at IS NULL
              AND (w.message_id IS NULL OR w.eligible_at<=?) LIMIT 1
        """, (owner, self.clock())).fetchone() is not None
