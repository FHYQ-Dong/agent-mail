"""Durable per-mailbox changes. An event is a hint, never a read receipt by itself."""

import asyncio


def install(db):
    # Called under the store's BEGIN IMMEDIATE. executescript would implicitly commit.
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mail_events'").fetchone():
        return
    db.execute("""CREATE TABLE mail_events(
        owner TEXT NOT NULL REFERENCES sessions(id),
        position INTEGER NOT NULL,
        kind TEXT NOT NULL,
        message_id TEXT REFERENCES messages(id),
        PRIMARY KEY(owner,position)) WITHOUT ROWID""")
    # Use the old seq as a sparse starting cursor. Self-mail gets a single record.
    db.execute("""INSERT INTO mail_events
        SELECT sender,seq,'snapshot',id FROM messages
        UNION ALL SELECT recipient,seq,'snapshot',id FROM messages WHERE sender<>recipient""")
    for kind, action in (
        ("created", "INSERT ON messages"),
        ("fetched", "UPDATE OF fetched_at ON messages WHEN OLD.fetched_at IS NULL AND NEW.fetched_at IS NOT NULL"),
        ("acked", "UPDATE OF acked_at ON messages WHEN OLD.acked_at IS NULL AND NEW.acked_at IS NOT NULL"),
    ):
        db.execute(f"""CREATE TRIGGER mail_{kind} AFTER {action}
            BEGIN
                INSERT INTO mail_events
                SELECT owner, COALESCE((SELECT MAX(position) FROM mail_events e
                                        WHERE e.owner=peers.owner),0)+1, '{kind}', NEW.id
                FROM (SELECT NEW.sender AS owner UNION SELECT NEW.recipient) peers;
            END""")
    db.execute("""CREATE TRIGGER mail_renamed AFTER UPDATE OF title ON sessions
        WHEN NEW.title <> OLD.title
        BEGIN
            INSERT INTO mail_events
            SELECT owner, COALESCE((SELECT MAX(position) FROM mail_events e
                                    WHERE e.owner=peers.owner),0)+1, 'renamed', NULL
            FROM (SELECT sender AS owner FROM messages WHERE recipient=NEW.id
                  UNION SELECT recipient FROM messages WHERE sender=NEW.id) peers;
        END""")


def head(db, owner):
    pos = db.execute("SELECT COALESCE(MAX(position),0) FROM mail_events WHERE owner=?", (owner,)).fetchone()[0]
    return f"{owner}:{pos}"


def changes(store, thread, cursor="", limit=100):
    """Read only this session's events. Never advance a cursor on behalf of a consumer."""
    if not 1 <= limit <= 100:
        raise ValueError("Expected limit 1..100")
    with store.reader() as db:
        db.execute("BEGIN")
        owner = store.identity(db, thread)
        pos = 0
        if cursor:
            key, _, raw = cursor.partition(":")
            if key != owner or not raw.isascii() or not raw.isdecimal() or len(raw) > 19:
                raise ValueError("Invalid cursor for this mailbox")
            pos = int(raw)
            if pos > 2**63 - 1 or (pos and not db.execute(
                "SELECT 1 FROM mail_events WHERE owner=? AND position=?", (owner, pos)
            ).fetchone()):
                raise ValueError("Unknown event cursor")
        rows = db.execute("""
            SELECT e.position,e.kind,e.message_id,m.seq,
                CASE WHEN m.id IS NULL THEN NULL WHEN m.sender=e.owner
                     THEN 'outgoing' ELSE 'incoming' END AS direction,
                CASE WHEN e.kind IN ('acked','snapshot') THEN m.acked_at END AS acked_at
            FROM mail_events e LEFT JOIN messages m ON m.id=e.message_id
            WHERE e.owner=? AND e.position>? ORDER BY e.position LIMIT ?
            """, (owner, pos, limit + 1)).fetchall()
        events = [dict(row) for row in rows[:limit]]
        if events:
            pos = events[-1]["position"]
        return {"mailbox_id": owner, "cursor": f"{owner}:{pos}", "events": events, "more": len(rows) > limit}


class Subscriptions:
    """One event loop per service. SQLite is authoritative across restarts and external writers."""

    def __init__(self):
        self._signal = asyncio.Event()

    def notify(self):
        signal, self._signal = self._signal, asyncio.Event()
        signal.set()

    async def wait(self, store, thread, cursor="", limit=100, wait_ms=0):
        if not 0 <= wait_ms <= 15000:
            raise ValueError("Expected wait_ms 0..15000")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait_ms / 1000
        while True:
            # Take the signal before querying so a concurrent commit cannot be missed.
            signal = self._signal
            page = await asyncio.to_thread(changes, store, thread, cursor, limit)
            remaining = deadline - loop.time()
            if page["events"] or remaining <= 0:
                return page
            try:
                await asyncio.wait_for(signal.wait(), min(remaining, 1.0))
            except asyncio.TimeoutError:
                pass
