import sqlite3
import tempfile
import unittest
from pathlib import Path

from agent_mail.local_store import Mailboxes
from agent_mail.sync import directory
from agent_mail.sync.client import drain_deferred
from agent_mail.sync.crypto import Device, raw
from agent_mail.sync.replica import Replica


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.a, self.b = [Replica(Mailboxes(Path(tmp.name) / f), Device.generate(), "owner") for f in "ab"]
        self.x = self.a.store.register("thread-secret", "Alice", "private/path", ["radio"])["mailbox_id"]
        self.a.store.register("hidden", "private")
        self.y = self.b.store.register("b", "Bob")["mailbox_id"]
        self.share([self.x])
        card = self.a.device_card
        directory.pair(self.b, card, card.fingerprint, share_all=True)

    def share(self, boxes):
        card = self.b.device_card
        directory.pair(self.a, card, card.fingerprint, boxes)

    def deliver(self, a, b):
        packet, = a.pending()
        self.assertEqual([packet], a.pending())
        a.submitted(packet["id"])
        envelope = {**packet, "from": a.device}
        self.assertTrue(b.receive(envelope))
        return envelope

    def test_scope_and_rename(self):
        old = self.deliver(self.a, self.b)
        self.assertNotIn(b"Alice", raw(old["packet"]))
        payload = self.b.keys.open(self.a.device_card, self.b.device_card, old["id"], old["packet"])
        self.assertEqual(payload["entries"], [{"box": self.x, "title": "Alice", "tags": ["radio"]}])
        self.assertEqual(self.b.store.search("radio")["sessions"][0]["mailbox_id"], self.x)
        self.deliver(self.b, self.a)
        self.assertEqual([], self.b.pending())
        self.a.store.register("thread-secret", "renamed")
        self.deliver(self.a, self.b)
        self.assertFalse(self.b.receive(old))
        self.assertEqual(self.b.store.search("renamed")["sessions"][0]["mailbox_id"], self.x)
        with self.assertRaises(sqlite3.IntegrityError):
            self.a.store.send("hidden", "no", "x", target=self.y)
        self.b.store.register("new", "new")
        self.deliver(self.b, self.a)
        self.assertTrue(self.a.store.search("new")["sessions"])

    def test_revoke(self):
        self.deliver(self.a, self.b)
        self.deliver(self.b, self.a)
        self.b.store.send("b", "pending", "id", target=self.x)
        directory.revoke(self.b, self.a.device)
        self.assertFalse(self.b.pending())
        self.assertFalse(self.b.store.search("Alice")["sessions"])
        with self.assertRaises(sqlite3.IntegrityError):
            self.b.store.send("b", "blocked", "id2", target=self.x)

    def test_manual(self):
        self.deliver(self.a, self.b)
        card = self.a.card(self.x)
        self.b.pair(self.y, card, card.fingerprint, "alias")
        self.b.revoke(self.y, self.x)
        self.a.store.register("thread-secret", "updated")
        self.deliver(self.a, self.b)
        with self.assertRaises(sqlite3.IntegrityError):
            self.b.store.send("b", "blocked", "id", target=self.x)
        self.b.pair(self.y, card, card.fingerprint, "alias")
        self.assertTrue(self.b.store.search("alias")["sessions"])

    def test_policy_change(self):
        self.deliver(self.a, self.b)
        self.deliver(self.b, self.a)
        self.share([self.a.store.register("hidden", "replacement")["mailbox_id"]])
        self.deliver(self.a, self.b)
        self.assertFalse(self.b.store.search("Alice")["sessions"])
        self.assertTrue(self.b.store.search("replacement")["sessions"])
        with self.assertRaises(ValueError):
            self.share([self.y])
        with self.assertRaises(ValueError):
            directory.pair(self.a, self.b.device_card, "bad", share_all=True)
        with self.assertRaises(ValueError):
            self.a.pair(self.x, self.b.device_card, self.b.device_card.fingerprint, "bad")

    def test_collision(self):
        with self.assertRaises(ValueError):
            directory.accept(self.b, self.a.device, {"revision": 1, "entries": [
                {"box": box, "title": "spoof", "tags": []} for box in (self.x, self.y)]})
        self.assertFalse(self.b.store.search("spoof")["sessions"])
        self.deliver(self.a, self.b)

    def test_local_selection(self):
        self.deliver(self.b, self.a)
        self.assertEqual(directory.select_mailboxes(self.a, ["title:Alice", "tag:radio", self.x]), [self.x])
        other = self.a.store.register("colleague", "Alice", tags=["radio"])["mailbox_id"]
        self.assertEqual(set(directory.select_mailboxes(self.a, ["tag:radio"])), {self.x, other})
        for invalid in ["title:Alice", "title:Bob", "tag:missing", self.y, "tag:"]:
            with self.assertRaises(ValueError):
                directory.select_mailboxes(self.a, [invalid])

    def test_device_name(self):
        self.deliver(self.b, self.a)
        directory.name_device(self.a, self.b.device, "工作站")
        result, = self.a.store.search("工作站")["sessions"]
        self.assertEqual(result["mailbox_id"], self.y)
        self.assertIn(self.b.device, result["project"])
        self.b.store.register("a2", "Bob")
        self.deliver(self.b, self.a)
        self.assertEqual(len(self.a.store.search("工作站")["sessions"]), 2)
        directory.name_device(self.a, self.b.device, "Lab")
        self.assertFalse(self.a.store.search("工作站")["sessions"])
        card = Device.generate().card("owner", directory.NIL)
        directory.pair(self.a, card, card.fingerprint, share_all=True)
        with self.assertRaises(ValueError):
            directory.name_device(self.a, card.device, "lab")

    def reversed_packets(self):
        self.deliver(self.b, self.a)
        self.a.store.send("thread-secret", "before directory", "first", target=self.y)
        snapshot, message = self.a.pending()
        envelope = {**message, "from": self.a.device}
        self.assertIsNone(self.b.receive(envelope))
        self.assertIsNone(self.b.receive(envelope))
        self.assertFalse(self.b.store.history("b")["messages"])
        return {**snapshot, "from": self.a.device}, envelope

    def test_directory_late_after_restart(self):
        snapshot, message = self.reversed_packets()
        self.b = Replica(Mailboxes(self.b.store.path), self.b.keys, self.b.tenant)
        self.assertTrue(self.b.receive(snapshot))
        stats = {"received": 0, "duplicates": 0, "rejected": 0}
        drain_deferred(self.b, stats)
        drain_deferred(self.b, stats)
        self.assertEqual(stats, {"received": 1, "duplicates": 0, "rejected": 0})
        self.assertFalse(self.b.receive(message))
        self.assertEqual(len(self.b.store.history("b")["messages"]), 1)

    def test_revoke_during_directory_wait(self):
        snapshot, _ = self.reversed_packets()
        directory.revoke(self.b, self.a.device)
        with self.assertRaises(ValueError):
            self.b.receive(snapshot)
        with self.b.store.reader() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM sync_deferred").fetchone()[0], 0)
        self.assertFalse(self.b.store.history("b")["messages"])

    def test_oversize_directory_pauses_only_auto_grants(self):
        self.deliver(self.a, self.b)
        self.b.store.register("large", "x" * 90001)
        self.assertFalse(self.b.pending())
        with self.b.store.reader() as db:
            self.assertEqual(db.execute("SELECT enabled FROM sync_devices").fetchone()[0], -1)
        self.assertFalse(self.b.store.search("Alice")["sessions"])
        card = self.a.device_card
        directory.pair(self.b, card, card.fingerprint, [self.y])
        self.assertTrue(self.b.store.search("Alice")["sessions"])
