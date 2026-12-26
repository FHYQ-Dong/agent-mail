import os
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path

from agent_mail.events import changes
from agent_mail.local_store import Mailboxes
from agent_mail.sync.client import client
from agent_mail.sync.crypto import Device, b64, raw
from agent_mail.sync.replica import Replica


class SyncTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.a, self.b = [Replica(Mailboxes(self.root / name), Device.generate(), "owner")
                          for name in ("a", "b")]
        self.ca = self.a.card(self.a.store.register("a", "private A")["mailbox_id"])
        self.cb = self.b.card(self.b.store.register("b", "private B")["mailbox_id"])

    def pair(self):
        self.a.pair(self.ca.box, self.cb, self.cb.fingerprint, "peer B")
        self.b.pair(self.cb.box, self.ca, self.ca.fingerprint, "peer A")

    def send(self):
        return self.a.store.send("a", "confidential", "key", target=self.cb.box)["message_id"]

    def test_trust(self):
        with self.assertRaises(ValueError):
            self.a.pair(self.ca.box, self.cb, "incorrect", "peer")
        other = self.b.keys.card("foreign", self.cb.box)
        with self.assertRaises(ValueError):
            self.a.pair(self.ca.box, other, other.fingerprint, "peer")
        self.pair()
        replaced = Device.generate().card("owner", self.cb.box)
        with self.assertRaises(ValueError):
            self.a.pair(self.ca.box, replaced, replaced.fingerprint, "peer")
        with self.assertRaises(ValueError):
            Replica(self.a.store, Device.generate(), "owner")
        self.a.store.register("other", "different")
        with self.assertRaises(sqlite3.IntegrityError):
            self.a.store.send("other", "blocked", "key", target=self.cb.box)
        self.assertFalse(self.a.pending())

    def test_restart_and_duplicate(self):
        self.pair()
        mid = self.send()
        self.assertEqual(mid, self.send())
        packet, = self.a.pending()
        restarted = Replica(Mailboxes(self.a.store.path), self.a.keys, "owner")
        self.assertEqual([packet], restarted.pending())
        packet["from"] = self.a.device
        self.assertTrue(self.b.receive(packet))
        self.assertFalse(Replica(self.b.store, self.b.keys, "owner").receive(packet))
        self.assertEqual(len(changes(self.b.store, "b")["events"]), 1)
        self.assertIsNone(self.b.store.history("b")["messages"][0]["fetched_at"])
        self.b.store.read_message("b", mid)
        self.b.store.ack("b", mid)
        self.b.store.ack("b", mid)
        ack, = self.b.pending()
        self.a.receive({"from": self.b.device, **ack})
        self.assertTrue(self.a.store.history("a")["messages"][0]["acked_at"])

    def test_relay_misdelivery_and_revoke(self):
        self.pair()
        self.send()
        packet, = self.a.pending()
        blob = bytearray(raw(packet["packet"]))
        blob[-1] ^= 1
        envelope = {"from": self.a.device, **packet}
        for mutation in ({"packet": b64(blob)}, {"id": str(uuid.uuid4())},
                         {"to": self.a.device}, {"from": "0" * 32}):
            with self.assertRaises(ValueError):
                self.b.receive(envelope | mutation)
        self.assertEqual(changes(self.b.store, "b")["events"], [])
        self.b.revoke(self.cb.box, self.ca.box)
        with self.assertRaises(ValueError):
            self.b.receive(envelope)
        self.a.revoke(self.ca.box, self.cb.box)
        self.assertFalse(self.a.pending())

    def test_signed_but_unauthorized(self):
        self.pair()
        unpaired = self.b.store.register("c", "unpaired")["mailbox_id"]
        for dst, expires in [(unpaired, 4102444800), (self.cb.box, 0)]:
            delivery = str(uuid.uuid4())
            data = {"src": self.ca.box, "dst": dst, "kind": "message", "mid": str(uuid.uuid4()),
                    "body": "not allowed", "expires": expires}
            value = self.a.keys.seal(self.ca, self.cb, delivery, data)
            with self.assertRaises(ValueError):
                self.b.receive({"from": self.a.device, "to": self.b.device, "id": delivery, "packet": value})
        self.assertFalse(self.b.store.history("c")["messages"])

    def test_transport(self):
        for url in ("http://example.com", "https://user@example.com", "http://127.0.0.1/path"):
            with self.assertRaises(ValueError):
                client(url, "token")

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI only")
    def test_protected_key(self):
        path = self.root / "key"
        self.a.keys.save(path)
        self.assertEqual(Device.load(path).card("owner", self.ca.box), self.ca)
        with self.assertRaises(FileExistsError):
            self.b.keys.save(path)
