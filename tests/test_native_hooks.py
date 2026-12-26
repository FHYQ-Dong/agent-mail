import json
import tempfile
import unittest
import uuid
from pathlib import Path

from agent_mail.local_store import Mailboxes
from agent_mail.native_hooks import EVENTS, configuration, notify


class NativeHooks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "test mail.db"
        self.store = Mailboxes(self.db)
        self.thread = str(uuid.uuid4())
        self.box = self.store.register(self.thread, "target")["mailbox_id"]
        self.store.register("source", "source")
        self.mid = self.send()

    def send(self):
        return self.store.send("source", "private-body", str(uuid.uuid4()), target=self.box)["message_id"]

    def event(self, name, **kwargs):
        return {"session_id": self.thread, "hook_event_name": name, **kwargs}

    def test_notification_is_separate_from_acceptance_read_and_ack(self):
        for name in EVENTS:
            result = notify(self.db, self.event(name))
            self.assertIn(self.mid, result["hookSpecificOutput"]["additionalContext"])
            self.assertNotIn("private-body", json.dumps(result))
            self.assertEqual({}, notify(self.db, self.event(name)))
            with self.store.reader() as db:
                self.assertEqual((None, None, None), tuple(db.execute("""SELECT fetched_at,acked_at,accepted_at
                    FROM messages JOIN wakeups ON messages.id=wakeups.message_id
                    WHERE messages.id=?""", (self.mid,)).fetchone()))
            self.mid = self.send()

    def test_stop_is_bounded_and_opt_in(self):
        event = self.event("Stop", stop_hook_active=False)
        self.assertEqual({}, notify(self.db, event))
        self.assertEqual({}, notify(self.db, self.event("Stop"), continue_once=True))
        self.assertEqual("block", notify(self.db, event, continue_once=True)["decision"])
        self.send()
        self.assertEqual({}, notify(self.db, self.event("Stop", stop_hook_active=True), continue_once=True))
        self.assertNotIn("Stop", configuration(self.db)["hooks"])
        self.assertIn("Stop", configuration(self.db, continue_once=True)["hooks"])

    def test_scope(self):
        for event in (self.event("SessionStart", agent_id="child"), self.event("Interrupt"),
                      {"session_id": str(uuid.uuid4()), "hook_event_name": "SessionStart"}):
            self.assertEqual({}, notify(self.db, event))
        self.assertEqual(2, len(self.store.search()["sessions"]))
        self.assertTrue(notify(self.db, self.event("SessionStart")))
