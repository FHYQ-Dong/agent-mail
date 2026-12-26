import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent_mail.local_store import Mailboxes


class Inboxes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name, "messages.db")
        self.store = Mailboxes(self.path)
        self.a = self.store.register("a", "同名", project="desktop")["mailbox_id"]
        self.b = self.store.register("b", "同名", tags=["RF"])["mailbox_id"]

    def send(self, key="key"):
        return self.store.send("a", "question", key, target=self.b)["message_id"]

    def test_independent_timeline_anchors(self):
        mid = self.send()
        first, = self.store.timeline("a", "fallback", "turn-a")["messages"]
        self.assertEqual(first["direction"], "outgoing")
        other, = self.store.timeline("b", "fallback", "turn-b")["messages"]
        self.assertEqual((other["id"], other["turn"]), (mid, "turn-b"))
        self.assertEqual(len(self.store.search("RF")["sessions"]), 1)
        self.assertIsNone(self.store.history("b")["messages"][0]["fetched_at"])
        self.send("later")
        restored = Mailboxes(self.path).timeline("a", "fallback", "turn-c")["messages"]
        self.assertEqual([m["turn"] for m in restored], ["turn-a", "turn-c"])
        self.assertEqual(self.store.timeline("c", "fallback", "turn-c")["messages"], [])

    def test_names(self):
        self.assertNotEqual(self.a, self.b)
        self.assertEqual(len(self.store.search("同名")["sessions"]), 2)
        self.assertEqual(self.store.search("rf")["sessions"][0]["mailbox_id"], self.b)
        with self.assertRaises(ValueError):
            self.store.send("a", "question", "x", target="同名")

    def test_restart_and_rename(self):
        mid = self.send()
        reopened = Mailboxes(self.path)
        self.assertEqual(reopened.register("b", "renamed")["mailbox_id"], self.b)
        self.assertEqual(reopened.inbox("b")["messages"][0]["id"], mid)
        self.assertEqual(Mailboxes(self.path).inbox("b")["messages"][0]["id"], mid)
        reopened.ack("b", mid)
        self.store.ack("b", mid)
        self.assertFalse(self.store.inbox("b")["messages"])
        self.assertTrue(self.store.inbox("b", include_acked=True)["messages"][0]["acked_at"])

    def test_history_is_not_consumption(self):
        mid = self.send()
        self.store.register("c", "同名")
        self.assertEqual(self.store.history("c")["messages"], [])
        first, = self.store.history("b", limit=1)["messages"]
        self.assertEqual((first["direction"], first["peer_id"]), ("incoming", self.a))
        self.assertIsNone(first["fetched_at"])
        with self.assertRaises(ValueError):
            self.store.ack("b", mid)
        self.store.inbox("b")
        self.store.ack("b", mid)
        self.store.send("b", "answer", "r", reply_to=mid)
        reopened = Mailboxes(self.path)
        tail, = reopened.history("b", after=first["seq"])["messages"]
        self.assertEqual((tail["direction"], tail["reply_to"]), ("outgoing", mid))
        sent, received = reopened.history("a")["messages"]
        self.assertTrue(sent["acked_at"])
        self.assertEqual(received["id"], tail["id"])
        self.assertIsNone(received["fetched_at"])
        with self.assertRaises(ValueError):
            reopened.history("unknown")
        with self.assertRaises(ValueError):
            reopened.history("b", limit=101)

    def test_fetch_one_out_of_order(self):
        ids = [self.send(str(i)) for i in range(25)]
        mid = ids[-1]
        with self.assertRaises(ValueError):
            self.store.read_message("a", mid)
        with self.assertRaises(ValueError):
            self.store.read_message("b", "missing")
        found = self.store.read_message("b", mid)["message"]
        self.assertEqual(found["sender"], self.a)
        self.assertTrue(found["fetched_at"])
        self.assertIsNone(found["acked_at"])
        rows = self.store.history("b", limit=25)["messages"]
        self.assertEqual([r["id"] for r in rows if r["fetched_at"]], [mid])
        with self.assertRaises(ValueError):
            self.store.ack("b", ids[0])
        self.store.ack("b", mid)
        replay = self.store.read_message("b", mid)["message"]
        self.assertTrue(replay["acked_at"])
        self.assertEqual(replay["fetched_at"], found["fetched_at"])

    def test_scope(self):
        mid = self.send()
        with self.assertRaises(ValueError):
            self.store.ack("b", mid)
        self.store.inbox("b")
        with self.assertRaises(ValueError):
            self.store.ack("a", mid)
        with self.assertRaises(ValueError):
            self.store.send("a", "fake reply", "bad", reply_to=mid)
        with self.assertRaises(ValueError):
            self.store.inbox("unknown")
        self.store.send("b", "answer", "key", reply_to=mid)
        reply, = self.store.inbox("a")["messages"]
        self.assertEqual((reply["sender"], reply["reply_to"]), (self.b, mid))

    def test_concurrent_retries(self):
        with ThreadPoolExecutor(6) as pool:
            ids = list(pool.map(self.send, ["key"] * 12))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(len(self.store.inbox("b")["messages"]), 1)
        with self.assertRaises(ValueError):
            self.store.send("a", "different", "key", target=self.b)

    def test_cursor(self):
        ids = [self.send(str(i)) for i in range(3)]
        page = self.store.inbox("b", limit=2)["messages"]
        tail = self.store.inbox("b", after=page[-1]["seq"])["messages"]
        self.assertEqual([r["id"] for r in page + tail], ids)


if __name__ == "__main__":
    unittest.main()
