import asyncio
import tempfile
import unittest
from pathlib import Path

from agent_mail.events import Subscriptions, changes
from agent_mail.local_store import Mailboxes


class MailEvents(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name, "mail.db")
        self.store = Mailboxes(self.path)
        self.a, self.b, self.c = [self.store.register(t, "same")["mailbox_id"] for t in "abc"]

    def send(self, key="req", target=None):
        return self.store.send("a", "private", key, target=target or self.b)["message_id"]

    def test_empty_snapshot_then_receipts(self):
        start = self.store.timeline("b", "ignored", "t")["cursor"]
        mid = self.send()
        self.assertEqual(mid, self.send())
        page = changes(self.store, "b", start)
        self.assertEqual([e["kind"] for e in page["events"]], ["created"])
        self.assertNotIn("private", str(page))
        self.assertIsNone(self.store.history("b")["messages"][0]["fetched_at"])
        self.store.inbox("b")
        self.store.read_message("b", mid)
        self.store.ack("b", mid)
        self.store.ack("b", mid)
        seen = changes(Mailboxes(self.path), "b", page["cursor"])
        self.assertEqual([e["kind"] for e in seen["events"]], ["fetched", "acked"])
        self.assertTrue(seen["events"][-1]["acked_at"])
        outgoing = changes(self.store, "a")["events"]
        self.assertEqual([e["direction"] for e in outgoing], ["outgoing"] * 3)
        self.assertEqual(changes(self.store, "c")["events"], [])

    def test_atomic_pagination_replay_and_scope(self):
        for i in range(4):
            self.send(str(i))
        page = changes(self.store, "b", limit=2)
        self.assertTrue(page["more"])
        tail = changes(self.store, "b", page["cursor"], limit=2)
        self.assertFalse(tail["more"])
        self.assertEqual(tail, changes(self.store, "b", page["cursor"]))
        self.assertEqual([e["position"] for e in page["events"]+tail["events"]], [1, 2, 3, 4])
        for invalid in [page["cursor"], "junk", self.c+":99", self.c+":9999999999999999999"]:
            with self.assertRaises(ValueError):
                changes(self.store, "c", invalid)
        with self.assertRaises(RuntimeError), self.store.transaction() as db:
            db.execute("UPDATE messages SET fetched_at=CURRENT_TIMESTAMP")
            raise RuntimeError("abort")
        self.assertEqual(changes(self.store, "b", tail["cursor"])["events"], [])

    def test_legacy_database_migration_and_rename(self):
        self.send(target=self.a)
        self.send("other")
        self.store.inbox("b")
        # Reproduce the old layout in the temporary database only.
        with self.store.transaction() as db:
            for trigger in ("created", "fetched", "acked", "renamed"):
                db.execute("DROP TRIGGER mail_" + trigger)
            db.execute("DROP TABLE mail_events")
        store = Mailboxes(self.path)
        self.assertEqual([e["kind"] for e in changes(store, "a")["events"]], ["snapshot"] * 2)
        start = store.timeline("b", "same", "t")["cursor"]
        store.register("a", "updated")
        store.register("a", "updated")
        self.send("last")
        self.assertEqual([e["kind"] for e in changes(store, "b", start)["events"]], ["renamed", "created"])
        self.assertEqual(changes(store, "c")["events"], [])
        with store.reader() as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_external_writer_and_timeout(self):
        async def run():
            sub = Subscriptions()
            initial = await sub.wait(self.store, "b", wait_ms=20)
            self.assertFalse(initial["events"])
            task = asyncio.create_task(sub.wait(self.store, "b", initial["cursor"], wait_ms=3000))
            await asyncio.sleep(.05)
            await asyncio.to_thread(self.send)
            page = await asyncio.wait_for(task, 2.5)
            self.assertEqual(page["events"][0]["kind"], "created")
            with self.assertRaises(ValueError):
                await sub.wait(self.store, "b", wait_ms=16000)
        asyncio.run(run())
