"""Shared loopback transport and durable wake-up loop for trusted local adapters."""
import http.client
import json
import sqlite3
import sys
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path

from agent_mail import auto_mail, events
from agent_mail.delivery import WakeLeases
from agent_mail.identity import session_key
from agent_mail.local_store import Mailboxes
from agent_mail.tool_access import dispatch


class Adapter:
    def __init__(self, database, harness, session, title, grace=5):
        self.database = Path(database).resolve()
        self.folder = Path(str(self.database) + ".runtime")
        self.binding = {"harness": harness, "session": session}
        self.key = session_key(harness, session)
        self.title = title.strip() or f"{harness} · {session[-8:]}"
        self.grace = grace
        self.stop = threading.Event()

    @contextmanager
    def connect(self):
        self.folder.mkdir(mode=0o700, exist_ok=True)
        with auto_mail.registered(self.folder), auto_mail.maintain(self.database, self.folder, self.grace):
            self.store = Mailboxes(self.database)
            self.leases = WakeLeases(self.store)
            with self.store.transaction() as db:
                db.execute("""INSERT INTO sessions(id,thread,title,project,tags)
                              VALUES(?,?,?,'','[]') ON CONFLICT(thread) DO NOTHING""",
                           (str(uuid.uuid4()), self.key, self.title))
                self.owner = self.store.identity(db, self.key)
                self.cursor = events.head(db, self.owner)
            try:
                yield self
            finally:
                self.stop.set()

    def request(self, request, role="agent"):
        def send(line):
            state = self.folder / "endpoint.json"
            info = json.loads(state.read_text()) if state.exists() else auto_mail.endpoint(
                self.database, self.folder, self.grace)
            return auto_mail.forward(info, line)

        return dispatch(request, json.dumps(request).encode(), self.binding, role, send)

    def wait(self):
        reply = self.request({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "mail_events", "arguments": {"cursor": self.cursor, "wait_ms": 2000}},
        }, "host")
        result = reply.get("result")
        if not result or result.get("isError"):
            raise RuntimeError("Event subscription unavailable")
        page = result.get("structuredContent") or json.loads(result["content"][0]["text"])
        if page["mailbox_id"] != self.owner:
            raise RuntimeError("Mailbox changed during subscription")
        self.cursor = page["cursor"]

    def listen(self, deliver, max_notifications=None):
        """The cursor is a wake hint. Outstanding leases survive a crash or missed hint."""
        backoff = .25
        remaining = max_notifications
        while not self.stop.is_set() and (remaining is None or remaining > 0):
            try:
                if self.leases.due_threads([self.key]):
                    claim = self.leases.claim(self.key)
                    if claim and not self.stop.is_set():
                        mid, ticket = claim
                        if str(uuid.UUID(mid)) != mid:
                            raise ValueError("Invalid message ID")
                        if remaining is not None:
                            remaining -= 1
                        if deliver(mid):
                            self.leases.accepted(mid, ticket, thread=self.key)
                            continue
                self.wait()
                backoff = .25
            except (OSError, http.client.HTTPException, sqlite3.Error, RuntimeError, ValueError) as exc:
                if not self.stop.is_set():
                    print(f"Agent Mail subscriber: {type(exc).__name__}, retrying", file=sys.stderr)
                self.stop.wait(backoff)
                backoff = min(backoff * 2, 5)
