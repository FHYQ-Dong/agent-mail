"""Observe Agent Mail traffic from a terminal. Never consume or acknowledge messages."""
import argparse
import json
import sqlite3
import time
import unicodedata
from contextlib import closing
from pathlib import Path


def safe(value):
    return "".join(f"\\u{ord(ch):04x}" if unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
                   else ch for ch in str(value))


def connect(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    return db


def resolve(db, selector):
    if selector is None:
        return None
    if selector.startswith("title:"):
        rows = db.execute("SELECT id FROM sessions WHERE title=?", (selector[6:],)).fetchall()
    else:
        rows = db.execute("SELECT id FROM sessions WHERE id=?", (selector,)).fetchall()
    if len(rows) != 1:
        raise ValueError("No unique session. Use --list and select a mailbox UUID")
    return rows[0][0]


def snapshot(db, mailbox, limit, after=None):
    sync = db.execute("SELECT 1 FROM sqlite_master WHERE name='sync_out'").fetchone()
    delivered = """(SELECT sent FROM sync_out WHERE message=m.id AND kind='message')""" if sync else "NULL"
    order = "DESC" if after is None else "ASC"
    rows = db.execute(f"""
        SELECT m.seq,m.id,m.stored_at,m.fetched_at,m.acked_at,m.reply_to,m.body,
          s.id AS sender,s.title AS sender_title,s.project AS sender_project,
          r.id AS recipient,r.title AS recipient_title,r.project AS recipient_project,
          {delivered} AS submitted
        FROM messages m JOIN sessions s ON m.sender=s.id JOIN sessions r ON m.recipient=r.id
        WHERE (:owner IS NULL OR m.sender=:owner OR m.recipient=:owner) AND m.seq>:after
        ORDER BY m.seq {order} LIMIT :limit
    """, {"owner": mailbox, "after": after or 0, "limit": limit}).fetchall()
    if after is None:
        rows.reverse()
    return [dict(row) for row in rows]


def state(row):
    if row["acked_at"]:
        return "acknowledged"
    if row["fetched_at"]:
        return "fetched"
    return {None: "stored", -1: "cancelled", 0: "queued", 1: "submitted"}[row["submitted"]]


def render(row, as_json=False, update=False):
    status = state(row)
    if as_json:
        return json.dumps({**row, "state": status, "update": update})
    header = f"#{row['seq']} [{status}] {row['stored_at']} UTC"
    if update:
        return f"{header}  {row['id']}"
    parties = [f"{safe(row[key + '_title'])} ({row[key][:8]})" for key in ("sender", "recipient")]
    reply = "  reply to " + safe(row["reply_to"]) if row["reply_to"] else ""
    return (f"{header}  {safe(row['id'])}{reply}\n  {parties[0]} -> {parties[1]}\n"
            + "\n".join("    " + safe(line) for line in row["body"].split("\n")))


def observe(db, mailbox, limit, follow, as_json):
    version = db.execute("PRAGMA data_version").fetchone()[0]
    initial = snapshot(db, mailbox, limit)
    last = 0
    previous = {}
    for row in initial:
        print(render(row, as_json), flush=True)
        last = row["seq"]
        previous[last] = state(row)
    while follow:
        time.sleep(.5)
        current = db.execute("PRAGMA data_version").fetchone()[0]
        if current == version:
            continue
        version = current
        while True:
            rows = snapshot(db, mailbox, limit, after=last)
            for row in rows:
                print(render(row, as_json), flush=True)
                last = row["seq"]
                previous[last] = state(row)
            if len(rows) < limit:
                break
        recent = snapshot(db, mailbox, limit)
        for row in recent:
            if row["seq"] in previous and state(row) != previous[row["seq"]]:
                print(render(row, as_json, update=True), flush=True)
        previous = {row["seq"]: state(row) for row in recent}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--list", action="store_true", help="Show registered mailboxes")
    parser.add_argument("--mailbox", help="UUID or title:NAME")
    parser.add_argument("--limit", type=int, default=20, help="History and status update window, 1..500")
    parser.add_argument("--follow", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.limit <= 500:
        parser.error("Expected limit 1..500")
    try:
        with closing(connect(args.database)) as db:
            if args.list:
                for row in db.execute("SELECT id,title,project FROM sessions ORDER BY title,id"):
                    print(json.dumps(dict(row)) if args.json else "  ".join(safe(x) for x in row))
            else:
                observe(db, resolve(db, args.mailbox), args.limit, args.follow, args.json)
    except KeyboardInterrupt:
        return
    except (sqlite3.Error, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
