import json
import tempfile
import unittest
import uuid
from pathlib import Path

from agent_mail.local_store import Mailboxes
from agent_mail.native_stdio import Bridge, allowed, is_stdio


def wire(**data):
    return json.dumps(data).encode()


class NativeBridge(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        db = Path(directory.name) / "test.db"
        self.path = Path(directory.name) / "allow.json"
        self.store = Mailboxes(db)
        self.tid = str(uuid.uuid4())
        self.store.register("a", "A")
        box = self.store.register(self.tid, "B")["mailbox_id"]
        self.mid = self.store.send("a", "never include this", "nonce", target=box)["message_id"]
        self.bridge = Bridge(db, self.path, 1)

    def test_launch(self):
        self.assertTrue(is_stdio(["-c", "features.code_mode_host=true", "app-server", "--analytics-default-enabled"]))
        self.assertTrue(is_stdio(["app-server", "--listen", "stdio://"]))
        for argv in (["exec", "app-server"], ["app-server", "--listen", "unix://"],
                     ["app-server", "proxy"], ["app-server", "--listen=ws://127.0.0.1:8888"]):
            self.assertFalse(is_stdio(argv))

    def test_allowlist(self):
        self.assertEqual(set(), allowed(self.path))
        for content in ("broken", "[1]", json.dumps([self.tid, "*"])):
            self.path.write_text(content)
            self.assertEqual(set(), allowed(self.path))
        self.path.write_text(json.dumps([self.tid]), encoding="utf-8-sig")
        self.assertEqual({self.tid}, allowed(self.path))

    def test_resume(self):
        self.path.write_text(json.dumps([self.tid]))
        req = wire(method="thread/resume", id=3, params={"threadId": self.tid})
        result = wire(id=3, result={"thread": {"id": self.tid, "status": {"type": "idle"}}})
        self.assertFalse(self.bridge.observe(result))
        self.assertIsNone(self.bridge.next_frame())
        self.bridge.track_host(req)
        self.assertFalse(self.bridge.observe(wire(id=3, error={"code": 1})))
        self.assertIsNone(self.bridge.next_frame())
        self.bridge.track_host(req)
        self.assertFalse(self.bridge.observe(result))
        frame = self.bridge.next_frame()
        self.assertNotIn(b"never include this", frame)
        self.assertIn(self.mid.encode(), frame)
        self.assertFalse(self.bridge.observe(wire(id="foreign", result={})))
        self.assertTrue(self.bridge.observe(wire(id=json.loads(frame)["id"], error={"code": 1})))
        with self.store.reader() as db:
            self.assertIsNone(db.execute("SELECT accepted_at FROM wakeups").fetchone()[0])
        self.assertEqual(0, self.bridge.budget)

    def test_close(self):
        self.bridge.observe(wire(method="turn/completed", params={"threadId": self.tid, "turn": {"status":"completed"}}))
        self.assertIsNone(self.bridge.next_frame())
        self.path.write_text(json.dumps([self.tid]))
        self.bridge.observe(wire(method="thread/closed", params={"threadId": self.tid}))
        self.assertIsNone(self.bridge.next_frame())

    def test_removed_after_claim(self):
        self.path.write_text(json.dumps([self.tid]))
        self.bridge.observe(wire(method="turn/completed", params={"threadId": self.tid, "turn": {"status":"completed"}}))
        frame = self.bridge.next_frame()
        self.path.unlink()
        self.assertFalse(self.bridge.may_write(frame))
        self.assertFalse(self.bridge.pending)

    def test_new_host_turn_after_claim(self):
        self.path.write_text(json.dumps([self.tid]))
        self.bridge.observe(wire(method="turn/completed", params={"threadId": self.tid, "turn": {"status":"completed"}}))
        frame = self.bridge.next_frame()
        self.bridge.track_host(wire(id=9, method="turn/start", params={"threadId": self.tid}))
        self.assertFalse(self.bridge.may_write(frame))
        self.assertFalse(self.bridge.pending)
