import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_mail.adapters.codex.native_delivery import NativeDelivery
from agent_mail.local_store import Mailboxes


class Delivery(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Mailboxes(Path(temp.name) / "mail.db")
        self.store.register("a", "same")
        self.box = self.store.register("b", "same")["mailbox_id"]
        self.mid = self.store.send("a", "private body", "1", target=self.box)["message_id"]
        self.now = 0
        self.receiver = self.reopen()

    def reopen(self):
        return NativeDelivery(Mailboxes(self.store.path), clock=lambda: self.now, lease=5, remind_after=60)

    def test_live_reminder_policy(self):
        self.store.read_message("b", self.mid)
        with self.store.transaction() as db:
            db.execute("UPDATE messages SET fetched_at=datetime(10000,'unixepoch')")
            db.execute("INSERT INTO wake_policy VALUES(1,2,15)")
        self.now = 10899
        self.assertIsNone(self.receiver.claim("b"))
        self.now += 1
        self.assertEqual(self.receiver.due_threads(["b"]), ["b"])
        self.store.send("b", "response", "2", reply_to=self.mid)
        self.assertIsNone(self.receiver.claim("b"))
        with self.store.transaction() as db:
            db.execute("UPDATE messages SET stored_at=datetime(11000,'unixepoch')")
            db.execute("UPDATE wake_policy SET mode=3")
        self.now = 11900
        self.assertEqual(self.receiver.claim("b")[0], self.mid)
        self.store.ack("b", self.mid)
        self.now += 3600
        self.assertIsNone(self.receiver.claim("b"))

    def test_active_read_and_reply_stop_reminders_across_restart(self):
        self.store.read_message("b", self.mid)
        second = self.store.send("a", "more", "2", target=self.box)["message_id"]
        self.store.send("b", "response", "3", reply_to=second)
        self.assertEqual(self.reopen().due_threads(["b"]), [])
        self.assertIsNone(self.reopen().claim("b"))
        with self.store.transaction() as db:
            db.execute("INSERT INTO manual_reminders VALUES(?)", (self.mid,))
        self.assertEqual(self.reopen().claim("b")[0], self.mid)
        self.now += 3600
        self.assertIsNone(self.reopen().claim("b"))
        with self.store.reader() as db:
            self.assertEqual(db.execute("SELECT count(acked_at) FROM messages").fetchone()[0], 0)

    def test_scoped_receipt(self):
        lease = self.receiver.claim("b")
        with self.assertRaises(ValueError):
            self.receiver.accepted(*lease, thread="a")
        self.receiver.accepted(*lease, thread="b")
        self.assertIsNone(self.receiver.claim("b"))

    def test_race_restart_and_confirmation(self):
        with ThreadPoolExecutor(6) as workers:
            claims = list(workers.map(lambda _: self.reopen().claim("b"), range(6)))
        first, = [c for c in claims if c]
        self.assertEqual(first[0], self.mid)
        self.assertIsNone(self.receiver.claim("a"))
        self.now = 5
        second = self.receiver.claim("b")
        with self.assertRaises(RuntimeError):
            self.receiver.accepted(*first)
        self.receiver.accepted(*second)
        self.assertIsNone(self.reopen().claim("b"))
        self.assertIsNone(self.store.history("b")["messages"][0]["fetched_at"])
        self.now = 65
        self.assertEqual(self.reopen().claim("b")[0], self.mid)
        self.store.inbox("b")
        self.store.ack("b", self.mid)
        self.now = 3600
        self.assertIsNone(self.reopen().claim("b"))

    def test_timeout_and_backlog(self):
        def rpc(method, threadId, items):
            self.assertEqual((method, threadId), ("thread/inject_items", "b"))
            self.assertEqual(items[0]["type"], "agent_message")
            self.assertNotIn("private body", str(items))
            self.assertIn(self.mid, str(items))
            self.assertIsNone(self.reopen().claim("b"))
            raise TimeoutError

        with self.assertRaises(TimeoutError):
            self.receiver.dispatch_one("b", rpc)
        self.assertIsNone(self.reopen().claim("b"))
        next_id = self.store.send("a", "next", "2", target=self.box)["message_id"]
        self.assertEqual(self.reopen().dispatch_one("b", lambda *a, **kw: {}), next_id)
        self.now = 5
        self.assertEqual(self.reopen().dispatch_one("b", lambda *a, **kw: {}), self.mid)

    def test_watch_waits_for_idle(self):
        states = iter(["notLoaded", "active", "idle"])
        stop = threading.Event()
        received = []

        def rpc(method, **params):
            if method == "thread/read":
                return {"thread": {"id": "b", "status": {"type": next(states)}}}
            self.assertEqual(method, "thread/inject_items")
            self.assertEqual(list(states), [])
            return {}

        def delivered(mid):
            received.append(mid)
            stop.set()

        self.receiver.watch("b", rpc, stop, interval=.001, on_delivery=delivered)
        self.assertEqual(received, [self.mid])

    def test_rejected_rpc(self):
        with self.assertRaises(RuntimeError):
            self.receiver.dispatch_one("b", lambda *a, **kw: {"error": "not loaded"})
        self.now = 5
        self.assertEqual(self.receiver.claim("b")[0], self.mid)


if __name__ == "__main__":
    unittest.main()
