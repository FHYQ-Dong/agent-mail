"""Durable wake-up delivery for a host that owns a connected Codex thread."""
import time
import uuid

_DUE = """
    SELECT id FROM wake_candidates WHERE recipient=? AND eligible_at<=? ORDER BY seq LIMIT 1
"""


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
            db.execute("""CREATE TABLE IF NOT EXISTS manual_reminders(
                message_id TEXT PRIMARY KEY REFERENCES messages(id))""")
            db.execute("CREATE INDEX IF NOT EXISTS mail_replies ON messages(reply_to,sender)")

            db.execute("""CREATE TABLE IF NOT EXISTS wake_policy(singleton INTEGER PRIMARY KEY CHECK(singleton=1),
 mode INTEGER NOT NULL CHECK(mode BETWEEN 1 AND 3), minutes INTEGER NOT NULL CHECK(minutes IN (15,30,60,120)));""")
            if db.execute("""SELECT 1 FROM sqlite_master WHERE type='view' AND name='wake_candidates'
                             AND instr(sql,'wake_policy')=0""").fetchone():
                db.execute("DROP VIEW wake_candidates")
            db.execute("""CREATE VIEW IF NOT EXISTS wake_candidates AS
 SELECT m.id,m.seq,m.recipient,m.reply_to,w.ticket,
 CASE WHEN r.message_id IS NOT NULL AND w.ticket IS NULL THEN 0
      WHEN m.fetched_at IS NULL AND last_reply IS NULL THEN COALESCE(w.eligible_at,0)
      ELSE max(CASE WHEN w.ticket IS NOT NULL THEN w.eligible_at ELSE 0 END,
        max(COALESCE(unixepoch(m.fetched_at),0),COALESCE(unixepoch(last_reply),0),COALESCE(w.accepted_at,0))+60*p.minutes)
 END eligible_at
 FROM (SELECT x.*,(SELECT a.stored_at FROM messages a WHERE a.reply_to=x.id AND a.sender=x.recipient
                   ORDER BY a.seq DESC LIMIT 1) last_reply FROM messages x) m
 LEFT JOIN wake_policy p ON p.singleton=1
 LEFT JOIN wakeups w ON w.message_id=m.id
 LEFT JOIN manual_reminders r ON r.message_id=m.id
 WHERE m.acked_at IS NULL AND (r.message_id IS NOT NULL OR p.mode=3 OR
 (last_reply IS NULL AND (m.fetched_at IS NULL OR p.mode=2)));""")

    def claim(self, thread):
        """Lease one pending notification. Never fetch or acknowledge the body."""
        with self.store.transaction() as db:
            now = self.clock()
            owner = self.store.identity(db, thread)
            row = db.execute(_DUE, (owner, now)).fetchone()
            if row is None:
                return None
            ticket = str(uuid.uuid4())
            db.execute("""INSERT INTO wakeups(message_id,ticket,eligible_at,attempts)
                          VALUES(?,?,?,1)
                          ON CONFLICT(message_id) DO UPDATE SET
                            ticket=excluded.ticket,eligible_at=excluded.eligible_at,
                            attempts=wakeups.attempts+1""", (row["id"], ticket, now + self.lease))
            db.execute("DELETE FROM manual_reminders WHERE message_id=?", (row["id"],))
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
        return db.execute(_DUE, (owner, self.clock())).fetchone() is not None
